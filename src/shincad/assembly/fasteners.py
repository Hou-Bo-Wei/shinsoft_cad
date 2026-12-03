"""智慧扣件: fill the holes of a hole pattern (or a chosen set of holes) with screws, washers and nuts in one command.

The pieces are placed through ``stdpart_insert`` (concentric to the hole + coincident to the face they sit on), stacked
on each other: on the *entrance* side of the hole (the end facing the viewer) the washer and then the screw head; on the
*far* side the washers and the nut. ``entrance_stop`` is also what a drop from the 設計庫 onto a hole uses.

No Qt.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np

from shincad.assembly import nested, patterns
from shincad.assembly.library import library
from shincad.assembly.model import Assembly, get_assembly
from shincad.core.commands import CommandError

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["DEFAULT_TOWARD", "describe_hole", "entrance_stop", "fill_holes", "similar_holes"]

#: The direction towards the viewer when nobody says (an isometric view from the front, right and above).
DEFAULT_TOWARD = (0.4, -0.6, 0.7)


class HoleInfo:
    """A hole (cylindrical face of a component) in world coordinates and the flat faces at its two ends."""

    def __init__(self, component: str, index: int, radius: float, point: np.ndarray, axis: np.ndarray,
                 ends: list[tuple[int, np.ndarray, np.ndarray]]) -> None:
        self.component = component
        self.index = index
        self.radius = radius
        self.point = point
        self.axis = axis
        #: (face index, outward normal, a point on it) of the flat faces the hole ends in
        self.ends = ends

    @property
    def ref(self) -> dict[str, Any]:
        return {"component": self.component, "index": self.index}

    def depth(self) -> float | None:
        if len(self.ends) < 2:
            return None
        return abs(float((self.ends[0][2] - self.ends[1][2]) @ self.axis))


def _shape_and_pose(assembly: Assembly, component_id: str):  # type: ignore[no-untyped-def]
    try:
        record = nested.component_record(assembly, component_id)
    except KeyError as exc:
        raise CommandError(exc.args[0]) from None
    shape, error = library.load(record.part_path, record.config)
    if shape is None:
        raise CommandError(error or f"零組件 {component_id} 沒有實體")
    pose = nested.world_pose(assembly, component_id)
    if pose is None:
        raise CommandError(f"找不到零組件 {component_id} 的位置")
    return shape, pose


def describe_hole(assembly: Assembly, component_id: str, index: int) -> HoleInfo:
    """The hole behind cylindrical face ``index`` of ``component_id`` (``CommandError`` when it is not one)."""
    from shincad.kernel import references as refs
    from shincad.kernel.topology import list_edges, list_faces

    shape, pose = _shape_and_pose(assembly, component_id)
    faces = list_faces(shape)
    if not 0 <= index < len(faces):
        raise CommandError(f"零組件 {component_id} 沒有編號 {index} 的面")
    face = faces[index]
    if face.surface_type != "cylinder" or not face.radius:
        raise CommandError("孔必須是圓柱面（孔的內壁或軸的外面）")
    point, direction = (np.array(v, dtype=float) for v in refs.face_axis_line(shape, index))
    centre = np.array(face.center, dtype=float)
    point = point + direction * float((centre - point) @ direction)
    rot, shift = pose[:3, :3], pose[:3, 3]
    ends: list[tuple[int, np.ndarray, np.ndarray]] = []
    for edge in list_edges(shape):
        if index not in edge.face_indices:
            continue
        for other in edge.face_indices:
            if other == index or any(e[0] == other for e in ends):
                continue
            neighbour = faces[other]
            if neighbour.surface_type != "plane" or neighbour.normal is None:
                continue
            if abs(float(np.dot(neighbour.normal, direction))) < 0.999:
                continue
            ends.append((other, rot @ np.array(neighbour.normal), rot @ np.array(neighbour.center) + shift))
    return HoleInfo(component_id, index, float(face.radius), rot @ point + shift, rot @ direction, ends)


def similar_holes(assembly: Assembly, component_id: str, index: int) -> list[int]:
    """Face indices of the holes of ``component_id`` that look like hole ``index`` (same radius, parallel axis, one
    face per hole); the given one first."""
    shape, _pose = _shape_and_pose(assembly, component_id)
    try:
        return [i for i, _p, _d in patterns.hole_faces(shape, index)]
    except ValueError as exc:
        raise CommandError(str(exc)) from None


def _toward(value: Any) -> np.ndarray:
    vector = np.array(value if value is not None else DEFAULT_TOWARD, dtype=float)
    norm = float(np.linalg.norm(vector))
    return vector / norm if norm > 1e-9 else np.array(DEFAULT_TOWARD) / np.linalg.norm(DEFAULT_TOWARD)


def _pick_ends(hole: HoleInfo, toward: np.ndarray, flip: bool = False) -> tuple[tuple[int, np.ndarray, np.ndarray] | None,
                                                                            tuple[int, np.ndarray, np.ndarray] | None]:
    """(entrance, far): the end of the hole facing the viewer first (or the other way round with ``flip``)."""
    ends = sorted(hole.ends, key=lambda e: -float(e[1] @ toward))
    if not ends:
        return None, None
    if flip and len(ends) > 1:
        ends = ends[::-1]
    return ends[0], (ends[1] if len(ends) > 1 else None)


def entrance_stop(assembly: Assembly, hole: dict, toward: Any = None, flip: bool = False) -> dict | None:
    """The flat face a part inserted into ``hole`` sits on: the end of the hole facing ``toward`` (the viewer)."""
    info = describe_hole(assembly, hole["component"], hole["index"])
    entrance, _far = _pick_ends(info, _toward(toward), flip)
    return None if entrance is None else {"component": info.component, "index": entrance[0]}


def _top_face(shape) -> int:  # type: ignore[no-untyped-def]
    """The face a part is stacked on: the flat face with a +Z normal at the largest height."""
    from shincad.kernel.topology import list_faces

    best = None
    for face in list_faces(shape):
        if face.surface_type == "plane" and face.normal is not None and face.normal[2] > 0.999999:
            if best is None or face.center[2] > best[0]:
                best = (face.center[2], face.index)
    if best is None:
        raise CommandError("標準件沒有可以疊上去的頂面")
    return best[1]


def _choose_size(hole_radius: float, standard: str) -> str:
    """The metric size whose clearance hole is closest to the hole (the plain washer's inner diameter)."""
    from shincad import stdparts

    washer = stdparts.get_standard("ISO 7089")
    target = stdparts.get_standard(standard)
    best = None
    for size in target.sizes:
        if size not in washer.table:
            continue
        gap = abs(washer.table[size]["d1"] / 2.0 - hole_radius)
        if best is None or gap < best[0]:
            best = (gap, size)
    if best is None or best[0] > 0.35 * hole_radius + 0.6:
        raise CommandError(f"孔的直徑 {2 * hole_radius:g} mm 找不到對應的 {standard} 尺寸，請指定 size")
    return best[1]


def _thickness(kind, spec) -> float:  # type: ignore[no-untyped-def]
    d = spec.dims
    if "h" in d:
        return float(d["h"])
    if "m" in d:
        return float(d["m"])
    if "s" in d and kind.key == "din127":
        return 2.0 * float(d["s"])
    return 0.0


def _auto_length(screw, size: str, depth: float | None, stack: float, head_side: float) -> float:  # type: ignore[no-untyped-def]
    """The shortest standard length that sticks out of the far stack by about one thread pitch..two."""
    from shincad.stdparts.catalog import _THREAD_PITCH

    pitch = _THREAD_PITCH.get(size, 1.0)
    wanted = (depth if depth is not None else 10.0) + head_side + stack + 1.5 * pitch
    lengths = screw.lengths(size)
    if not lengths:
        raise CommandError(f"{screw.standard} {size} 沒有可用的長度")
    for value in lengths:
        if value >= wanted - 1e-9:
            return float(value)
    return float(lengths[-1])


def fill_holes(document: "Document", params: dict) -> dict:
    """Implementation of the ``stdpart_smart_fasteners`` command (see its description)."""
    from shincad import stdparts
    from shincad.assembly.wave_y_commands import _cmd_stdpart_insert

    assembly = get_assembly(document)
    seeds = params.get("holes") or []
    if not seeds:
        raise CommandError("需要 holes（孔的清單，每項 {component, index}，index 是孔的圓柱面編號）")
    similar = bool(params.get("similar", True))
    toward = _toward(params.get("toward"))
    flip = bool(params.get("flip", False))
    targets: list[tuple[str, int]] = []
    for seed in seeds:
        component, index = seed["component"], int(seed["index"])
        indices = similar_holes(assembly, component, index) if similar else [index]
        for i in indices:
            if (component, i) not in targets:
                targets.append((component, i))
    standard = params.get("standard", "ISO 4762")
    screw = stdparts.get_standard(standard)
    if screw.role not in ("screw", "pin"):
        raise CommandError(f"{screw.standard} 不是螺釘或螺栓")
    flat, spring, nut = bool(params.get("washer", False)), bool(params.get("spring_washer", False)), bool(params.get("nut", False))
    nut_flat = bool(params.get("nut_washer", flat and nut))
    head_stack = ["ISO 7089"] if flat else []
    far_stack = (["ISO 7089"] if nut_flat else []) + (["DIN 127"] if spring else []) + ([params.get("nut_standard", "ISO 4032")] if nut else [])
    results: list[dict[str, Any]] = []
    all_ids: list[str] = []
    for component, index in targets:
        hole = describe_hole(get_assembly(document), component, index)
        size = params.get("size") or _choose_size(hole.radius, screw.standard)
        length = params.get("length")
        entrance, far = _pick_ends(hole, toward, flip)
        if entrance is None:
            raise CommandError("孔的兩端沒有平面，無法決定扣件的承靠面（請改用 stdpart_insert 指定 stop）")
        stop: dict[str, Any] = {"component": component, "index": entrance[0]}
        placed: list[str] = []
        mates: list[str] = []

        def put(standard_name: str, stop_face: dict[str, Any], *, length_mm: float | None = None) -> tuple[str, int | None]:
            call: dict[str, Any] = {"standard": standard_name, "size": size, "hole": hole.ref, "stop": stop_face}
            if length_mm is not None:
                call["length"] = length_mm
            out = _cmd_stdpart_insert(document, call)
            placed.append(out["component_id"])
            mates.extend(out.get("mates", []))
            part_path = out["path"]
            shape, _ = library.load(part_path)
            top = None
            if shape is not None:
                try:
                    top = _top_face(shape)
                except CommandError:
                    top = None
            return out["component_id"], top

        def top_stop(new_id: str, top: int | None) -> dict[str, Any]:
            if top is None:
                raise CommandError("標準件沒有可以疊上去的頂面")
            return {"component": new_id, "index": top}

        # washers (and the screw) on the entrance side
        face = stop
        head_height = 0.0
        for name in head_stack:
            new_id, top = put(name, face)
            face = top_stop(new_id, top)
            kind, spec = stdparts.spec_of(name, size)
            head_height += _thickness(kind, spec)
        if length is None:
            stack = 0.0
            for name in far_stack:
                kind, spec = stdparts.spec_of(name, size)
                stack += _thickness(kind, spec)
            length_mm = _auto_length(screw, size, hole.depth(), stack, head_height)
        else:
            length_mm = float(length)
        screw_id, _top = put(screw.standard, face, length_mm=length_mm if screw.has_length else None)
        # washers and the nut on the far side
        if far_stack:
            if far is None:
                raise CommandError("孔的另一端沒有平面，無法放螺帽或墊圈")
            face = {"component": component, "index": far[0]}
            for name in far_stack:
                new_id, top = put(name, face)
                if top is not None:
                    face = top_stop(new_id, top)
        results.append({"hole": {"component": component, "index": index}, "size": size, "length": length_mm,
                        "components": placed, "screw": screw_id, "mates": mates})
        all_ids.extend(placed)
    return {
        "count": len(results), "fasteners": results, "components": all_ids,
        "message": f"已在 {len(results)} 個孔放入 {screw.standard} {results[0]['size']}x{results[0]['length']:g}"
        + ("、墊圈" if flat else "") + ("、螺帽" if nut else ""),
    }
