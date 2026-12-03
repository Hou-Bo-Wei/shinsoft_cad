"""What a feature form previews: the part of the result the feature touches, as plain numpy data.

Everything here is free of Qt and VTK, so it may run on a worker thread (``feature_highlight`` does that):
a trial copy of the part is rebuilt with the form's values and compared with the shape before the feature.

* ``faces``   (圓角 / 倒角): the faces that did not exist before are drawn as a translucent overlay and the
  edges that vanished (the ones being rounded or chamfered) are drawn as thick lines;
* ``added``   (伸長填料, 旋轉, 掃出, 疊層拉伸, 肋 ...): the new material;
* ``removed`` (除料, 孔 ...): the removed material;
* ``result``  (薄殼, 拔模): the whole result, with the new and changed faces' edges as lines.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface

from shincad.core.document import Part
from shincad.core.features import Feature
from shincad.kernel.mesh import discretize_edges, tessellate_faces
from shincad.kernel.volume import measure_volume

#: Feature types that always show their new / changed faces (the edges they touch are drawn as lines).
FACE_TYPES = ("fillet", "chamfer")
#: Feature types previewed as the whole result.
RESULT_TYPES = ("shell", "draft")
#: Feature types that only hold parameters of the whole part: the whole part is previewed.
WHOLE_PART_TYPES = ("sheet_metal",)

#: Tessellation settings of the overlay (the same as the display of the model).
MESH_TOLERANCE = 0.1
MESH_ANGLE = 0.1
#: Two surfaces / points closer than this (mm) are the same.
SAME = 1e-5
EDGE_NEAR = 0.06


@dataclass
class PreviewData:
    """The drawable preview of one form state."""

    kind: str
    #: translucent triangles (K, 3, 3), None when there is nothing to fill
    fill: np.ndarray | None = None
    #: thick yellow polylines (touched edges / edges of the new faces)
    lines: list[np.ndarray] = field(default_factory=list)
    #: the whole result shape (what ``PropertyPanel.preview_changed`` carries)
    shape: object = None


@dataclass
class PreviewOutcome:
    """Result of one computation: ``data`` is None when the form values do not build (``message`` says why)."""

    data: PreviewData | None
    message: str = ""
    cancelled: bool = False


class Cancelled(Exception):
    """The values changed again while the preview was being built."""


# -- surface and curve signatures -------------------------------------------------------------------


def _unit(x: float, y: float, z: float) -> tuple[float, float, float]:
    length = math.sqrt(x * x + y * y + z * z) or 1.0
    return (x / length, y / length, z / length)


def _dot(a, b) -> float:  # type: ignore[no-untyped-def]
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _surface_signature(face) -> tuple:  # type: ignore[no-untyped-def]
    """What identifies the surface a face lies on (not its trimming): kind plus analytic parameters."""
    kind = face.geomType()
    try:
        adaptor = BRepAdaptor_Surface(face.wrapped, True)
        if kind == "PLANE":
            plane = adaptor.Plane()
            x, y = plane.XAxis().Direction(), plane.YAxis().Direction()
            normal = _unit(
                x.Y() * y.Z() - x.Z() * y.Y(), x.Z() * y.X() - x.X() * y.Z(), x.X() * y.Y() - x.Y() * y.X()
            )
            origin = plane.Location()
            return ("plane", normal, _dot(normal, (origin.X(), origin.Y(), origin.Z())))
        if kind == "CYLINDER":
            cylinder = adaptor.Cylinder()
            axis, loc = cylinder.Axis().Direction(), cylinder.Location()
            return ("cylinder", (axis.X(), axis.Y(), axis.Z()), (loc.X(), loc.Y(), loc.Z()), float(cylinder.Radius()))
        if kind == "SPHERE":
            sphere = adaptor.Sphere()
            loc = sphere.Location()
            return ("sphere", (loc.X(), loc.Y(), loc.Z()), float(sphere.Radius()))
        if kind == "CONE":
            cone = adaptor.Cone()
            axis, apex = cone.Axis().Direction(), cone.Apex()
            return ("cone", (axis.X(), axis.Y(), axis.Z()), (apex.X(), apex.Y(), apex.Z()), float(cone.SemiAngle()))
        if kind == "TORUS":
            torus = adaptor.Torus()
            axis, loc = torus.Axis().Direction(), torus.Location()
            return (
                "torus", (axis.X(), axis.Y(), axis.Z()), (loc.X(), loc.Y(), loc.Z()),
                float(torus.MajorRadius()), float(torus.MinorRadius()),
            )
    except Exception:  # noqa: BLE001  (an unreadable surface counts as a free-form one)
        pass
    center = face.Center()
    return ("free", kind, round(float(face.Area()), 3), round(center.x, 3), round(center.y, 3), round(center.z, 3))


def _line_distance(point, axis, origin) -> float:  # type: ignore[no-untyped-def]
    """Distance of ``point`` from the line through ``origin`` along the unit ``axis``."""
    d = (point[0] - origin[0], point[1] - origin[1], point[2] - origin[2])
    along = _dot(d, axis)
    return math.sqrt(max(_dot(d, d) - along * along, 0.0))


def _same_surface(a: tuple, b: tuple) -> bool:
    if a[0] != b[0]:
        return False
    kind = a[0]
    if kind == "plane":
        return abs(abs(_dot(a[1], b[1])) - 1.0) < 1e-9 and abs(a[2] - math.copysign(1.0, _dot(a[1], b[1])) * b[2]) < SAME
    if kind == "cylinder":
        return (
            abs(a[3] - b[3]) < SAME
            and abs(abs(_dot(a[1], b[1])) - 1.0) < 1e-9
            and _line_distance(b[2], a[1], a[2]) < SAME
        )
    if kind == "sphere":
        return abs(a[2] - b[2]) < SAME and math.dist(a[1], b[1]) < SAME
    if kind == "cone":
        return (
            abs(a[3] - b[3]) < 1e-7
            and abs(abs(_dot(a[1], b[1])) - 1.0) < 1e-9
            and math.dist(a[2], b[2]) < SAME
        )
    if kind == "torus":
        return (
            abs(a[3] - b[3]) < SAME and abs(a[4] - b[4]) < SAME
            and abs(abs(_dot(a[1], b[1])) - 1.0) < 1e-9 and math.dist(a[2], b[2]) < SAME
        )
    return a == b


def new_face_indices(before, after) -> list[int]:  # type: ignore[no-untyped-def]
    """Indices (into ``after.Faces()``) of the faces whose surface does not exist in ``before``."""
    known: dict[str, list[tuple]] = {}
    if before is not None:
        for face in before.Faces():
            signature = _surface_signature(face)
            known.setdefault(signature[0], []).append(signature)
    fresh = []
    for index, face in enumerate(after.Faces()):
        signature = _surface_signature(face)
        if not any(_same_surface(signature, other) for other in known.get(signature[0], ())):
            fresh.append(index)
    return fresh


def removed_edge_indices(before, after) -> list[int]:  # type: ignore[no-untyped-def]
    """Indices (into ``before.Edges()``) of the edges that are gone from ``after`` (rounded, chamfered ...).

    An edge counts as present when any of three sample points on it lies on an edge of ``after``: a neighbouring edge
    that was merely shortened keeps at least one of them.
    """
    if before is None:
        return []
    after_lines = [p.points for p in discretize_edges(after, 0.02)] if after.Edges() else []
    if not after_lines:
        return list(range(len(before.Edges())))
    starts = np.vstack([p[:-1] for p in after_lines if len(p) > 1])
    ends = np.vstack([p[1:] for p in after_lines if len(p) > 1])
    seg = ends - starts
    seg_len2 = np.maximum((seg * seg).sum(axis=1), 1e-18)
    gone = []
    for index, edge in enumerate(before.Edges()):
        near = False
        for t in (0.25, 0.5, 0.75):
            p = edge.positionAt(t)
            point = np.array([p.x, p.y, p.z])
            u = np.clip(((point - starts) * seg).sum(axis=1) / seg_len2, 0.0, 1.0)
            closest = starts + seg * u[:, None]
            if np.sqrt(((closest - point) ** 2).sum(axis=1).min()) < EDGE_NEAR:
                near = True
                break
        if not near:
            gone.append(index)
    return gone


# -- meshing -----------------------------------------------------------------------------------------


def _face_triangles(shape, indices: list[int] | None) -> np.ndarray | None:  # type: ignore[no-untyped-def]
    """Triangles (K, 3, 3) of the faces ``indices`` of ``shape`` (None: all faces)."""
    chunks = []
    for mesh in tessellate_faces(shape, MESH_TOLERANCE, MESH_ANGLE):
        if (indices is None or mesh.index in indices) and len(mesh.triangles):
            chunks.append(mesh.vertices[mesh.triangles])
    return np.concatenate(chunks) if chunks else None


def _edge_lines(shape, indices: list[int] | None) -> list[np.ndarray]:  # type: ignore[no-untyped-def]
    """Polylines of the edges ``indices`` of ``shape`` (None: all edges)."""
    if not shape.Edges():
        return []
    return [p.points for p in discretize_edges(shape, 0.05) if indices is None or p.index in indices]


def _face_edge_lines(shape, face_indices: list[int]) -> list[np.ndarray]:  # type: ignore[no-untyped-def]
    """Polylines of the edges that bound the faces ``face_indices`` of ``shape``."""
    wanted = set()
    faces = shape.Faces()
    edge_ids = {edge: i for i, edge in enumerate(shape.Edges())}
    for index in face_indices:
        for edge in faces[index].Edges():
            slot = edge_ids.get(edge)
            if slot is not None:
                wanted.add(slot)
    return _edge_lines(shape, sorted(wanted))


def _volume(shape) -> float | None:  # type: ignore[no-untyped-def]
    try:
        return measure_volume(shape).value if shape is not None and shape.Solids() else None
    except Exception:  # noqa: BLE001
        return None


def _difference(minuend, subtrahend):  # type: ignore[no-untyped-def]
    """``minuend`` minus ``subtrahend``, or None when there is no solid left (or the boolean fails)."""
    try:
        piece = minuend.cut(subtrahend)
        return piece if piece.Solids() else None
    except Exception:  # noqa: BLE001
        return None


def preview_data(type_name: str, before, after, cancel: Callable[[], bool] | None = None) -> PreviewData:  # type: ignore[no-untyped-def]
    """Compare the shape before the feature with the result and say what to draw.

    ``before`` / ``after`` are private copies (meshing marks the shape, so they must not be shared with the
    document's own shapes).
    """

    def check() -> None:
        if cancel is not None and cancel():
            raise Cancelled

    check()
    if type_name in WHOLE_PART_TYPES or before is None or not before.Solids():
        return PreviewData("added", _face_triangles(after, None), _edge_lines(after, None), after)
    if type_name in FACE_TYPES:
        fresh = new_face_indices(before, after)
        check()
        gone = removed_edge_indices(before, after)
        check()
        return PreviewData(
            "faces", _face_triangles(after, fresh), _edge_lines(before, gone) + _face_edge_lines(after, fresh), after
        )
    if type_name in RESULT_TYPES:
        fresh = new_face_indices(before, after)
        check()
        return PreviewData("result", _face_triangles(after, None), _face_edge_lines(after, fresh), after)
    v_before, v_after = _volume(before), _volume(after)
    if v_before is not None and v_after is not None:
        change = v_after - v_before
        threshold = max(1e-6, 1e-7 * v_before)
        if abs(change) > threshold:
            piece = _difference(after, before) if change > 0 else _difference(before, after)
            check()
            if piece is not None:
                return PreviewData("added" if change > 0 else "removed", _face_triangles(piece, None), _edge_lines(piece, None), after)
    fresh = new_face_indices(before, after)
    check()
    return PreviewData("result", _face_triangles(after, None), _face_edge_lines(after, fresh), after)


# -- the trial rebuild -------------------------------------------------------------------------------


def compute_preview(
    part_dict: dict,
    type_name: str,
    params: dict,
    feature_id: str | None,
    cancel: Callable[[], bool] | None = None,
) -> PreviewOutcome:
    """Build a trial copy of the part (``part_dict`` is ``Part.to_dict()``) with the form's values and describe the change.

    Safe to call on a worker thread: it touches no document object, no Qt and no VTK object.
    """
    try:
        trial = Part.from_dict(part_dict)
        if feature_id is None:
            trial.insert_feature(Feature(id="__preview__", type=type_name, name="預覽", params=dict(params)))
            target = "__preview__"
        else:
            trial.find(feature_id).params = dict(params)
            trial.find(feature_id).type = type_name  # a type switch (圓角 <-> 倒角) previews as the new type
            target = feature_id
            position = trial.index_of(feature_id) + 1
            if position < len(trial.features) and type_name not in WHOLE_PART_TYPES:
                trial.rollback = position  # like the form: later features do not matter here
        if cancel is not None and cancel():
            return PreviewOutcome(None, cancelled=True)
        trial.rebuild()
        status = trial.statuses.get(target)
        if status is None or status.state == "error":
            return PreviewOutcome(None, status.message if status is not None else "預覽失敗")
        if cancel is not None and cancel():
            return PreviewOutcome(None, cancelled=True)
        before = trial.before_shapes.get(target)
        after = trial.shape
        if after is None:
            return PreviewOutcome(None, "預覽失敗")
        # meshing marks a shape; the trial's shapes are private unless a configuration cache handed them out
        data = preview_data(
            type_name, before.copy() if before is not None else None, after.copy(), cancel
        )
        data.shape = after
        return PreviewOutcome(data)
    except Cancelled:
        return PreviewOutcome(None, cancelled=True)
    except Exception as exc:  # noqa: BLE001  (a preview must never break editing)
        return PreviewOutcome(None, f"預覽失敗：{exc}")
