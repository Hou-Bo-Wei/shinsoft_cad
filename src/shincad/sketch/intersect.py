"""Intersection curves (交叉曲線): where the sketch plane cuts the solid or one of its faces.

Each curve piece becomes a linked 「轉換圖元」 whose source is ``{"type": "section", "near": [x, y, z], "face": <face
selector spec, or a list of them, optional>, "kind": <OCC curve type>, "dir": [x, y, z]}``: ``near`` is the middle of the piece and
``dir`` its direction there; every rebuild computes the section again and takes the piece of the same kind and
direction that is nearest to ``near``, so the curves follow the model. A piece whose kind changes (a line that becomes an
arc) makes the rebuild fail with the usual message of a changed external reference.
"""

from __future__ import annotations

import math

import cadquery
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section

from shincad.kernel import references as refs
from shincad.kernel.errors import KernelError
from shincad.sketch.external import ExternalEnv, ExternalReferenceError, Geometry, _edge_geometry
from shincad.sketch.plane import SketchPlane

__all__ = ["section_items", "resolve_section"]

_DUPLICATE = 1e-5


def _plane_face(plane: SketchPlane, shape: cadquery.Shape) -> cadquery.Face:
    box = shape.BoundingBox()
    reach = 2.0 * box.DiagonalLength + 2.0 * math.dist(plane.origin, (box.center.x, box.center.y, box.center.z)) + 10.0
    return cadquery.Face.makePlane(
        2.0 * reach, 2.0 * reach, basePnt=cadquery.Vector(*plane.origin), dir=cadquery.Vector(*plane.normal)
    )


def _section_edges(shape: cadquery.Shape, plane: SketchPlane, face_spec: object | None) -> list[cadquery.Edge]:
    target: cadquery.Shape = shape
    if face_spec is not None:
        # one face spec, or a list of them (the faces picked in the 3D view)
        specs = face_spec if isinstance(face_spec, list) else [face_spec]
        picked: list[cadquery.Face] = []
        for spec in specs:
            try:
                index = refs.resolve_face_reference(shape, spec)
            except refs.StaleReferenceError as exc:
                raise ExternalReferenceError(str(exc)) from None
            face = shape.Faces()[index]
            if not any(face.isSame(other) for other in picked):
                picked.append(face)
        if not picked:
            raise ExternalReferenceError("沒有指定要求交的面")
        target = picked[0] if len(picked) == 1 else cadquery.Compound.makeCompound(picked)
    section = BRepAlgoAPI_Section(target.wrapped, _plane_face(plane, shape).wrapped)
    section.Build()
    if not section.IsDone():
        raise ExternalReferenceError("草圖平面與模型求交失敗")
    edges: list[cadquery.Edge] = []
    mids: list[cadquery.Vector] = []
    for edge in cadquery.Shape.cast(section.Shape()).Edges():
        mid = edge.positionAt(0.5)
        if any((mid - other).Length < _DUPLICATE for other in mids):
            continue
        mids.append(mid)
        edges.append(edge)
    return edges


def section_items(
    shape: cadquery.Shape | None, plane: SketchPlane, face_spec: object | None = None
) -> list[tuple[Geometry, dict]]:
    """``(geometry, source)`` of each piece of the intersection; ``ExternalReferenceError`` when there is none."""
    if shape is None or not shape.Edges():
        raise ExternalReferenceError("模型還沒有實體，沒有可求交的幾何")
    items: list[tuple[Geometry, dict]] = []
    for edge in _section_edges(shape, plane, face_spec):
        try:
            geometry = _edge_geometry(plane, edge, curved=True)
        except (ExternalReferenceError, KernelError):
            continue
        mid = edge.positionAt(0.5)
        tangent = edge.tangentAt(0.5)
        source: dict = {
            "type": "section", "near": [float(mid.x), float(mid.y), float(mid.z)], "kind": edge.geomType(),
            "dir": [float(tangent.x), float(tangent.y), float(tangent.z)],
        }
        if face_spec is not None:
            source["face"] = face_spec
        items.append((geometry, source))
    if not items:
        raise ExternalReferenceError("草圖平面沒有切到模型（或切到的位置沒有可轉成草圖的曲線）")
    return items


def resolve_section(source: dict, plane: SketchPlane, env: ExternalEnv) -> Geometry:
    """Current geometry of the piece of the intersection that a stored ``section`` source follows."""
    near = source.get("near")
    if env.shape is None or not isinstance(near, (list, tuple)) or len(near) != 3:
        raise ExternalReferenceError("交叉曲線的來源資料不完整")
    candidates = _section_edges(env.shape, plane, source.get("face"))
    if not candidates:
        raise ExternalReferenceError("草圖平面已經沒有切到模型")
    target = cadquery.Vector(*near)
    direction = source.get("dir")
    kind = source.get("kind")

    def penalty(edge: cadquery.Edge) -> float:
        score = (edge.positionAt(0.5) - target).Length
        if kind is not None and edge.geomType() != kind:
            score += 1e6
        if isinstance(direction, (list, tuple)) and len(direction) == 3:
            tangent = edge.tangentAt(0.5)
            along = abs(tangent.x * direction[0] + tangent.y * direction[1] + tangent.z * direction[2])
            if along < 0.9:  # more than about 25 degrees off: not the same piece
                score += 1e3
        return score

    best = min(candidates, key=penalty)
    return _edge_geometry(plane, best, curved=True)
