"""Geometric summary inspection for kernel shapes."""

from __future__ import annotations

import cadquery

from shincad.kernel.errors import KernelError
from shincad.kernel.volume import measure_volume


def shape_summary(shape: cadquery.Shape) -> dict:
    """Return a JSON-serializable summary dict of a shape.

    Rules:
    - ``volume`` = total volume of all solids inside the shape (0.0 when none).
    - ``area`` = surface area (0.0 for wire-like shapes without faces).
    - empty shapes (no sub-shapes at all) and vertices raise ``KernelError``.
    """
    vertices = shape.Vertices()
    edges = shape.Edges()
    faces = shape.Faces()
    if not vertices and not edges and not faces:
        raise KernelError("形狀為空（沒有任何子形狀），無法做幾何摘要")
    if isinstance(shape, cadquery.Vertex) or (not faces and not edges and vertices):
        # A vertex alone has no geometry to summarize.
        raise KernelError("頂點（Vertex）沒有體積或面積，無法做幾何摘要")

    solids = shape.Solids()
    # Shape.Volume() is off by up to 1e-3 on B-spline trimmed faces
    solid_volumes = [measure_volume(s).value for s in solids]
    volume = sum(solid_volumes, 0.0)
    bb = shape.BoundingBox()
    if solids:
        # A compound with solids and stray faces/edges has no meaningful
        # volumetric center; use only the solids for the center of mass.
        centers: list[cadquery.Vector] = []
        weights: list[float] = []
        for solid, solid_volume in zip(solids, solid_volumes):
            center = solid.Center()
            centers.append(center)
            weights.append(solid_volume)
        total = sum(weights)
        if total > 0.0:
            com = cadquery.Vector(
                (
                    sum(c.x * w for c, w in zip(centers, weights)) / total,
                    sum(c.y * w for c, w in zip(centers, weights)) / total,
                    sum(c.z * w for c, w in zip(centers, weights)) / total,
                )
            )
        else:
            com = shape.Center()
    else:
        com = shape.Center()
    summary = {
        "volume": float(volume),
        "area": float(shape.Area()),
        "bbox": {
            "min": [float(bb.xmin), float(bb.ymin), float(bb.zmin)],
            "max": [float(bb.xmax), float(bb.ymax), float(bb.zmax)],
        },
        "center_of_mass": [float(com.x), float(com.y), float(com.z)],
        "counts": {"solids": len(solids), "faces": len(faces), "edges": len(edges), "vertices": len(vertices)},
    }
    if len(solids) > 1:
        # a multibody part: what a body reference ({"kind": "body", "center", "volume"}) needs
        summary["bodies"] = [
            {"center": [float(s.Center().x), float(s.Center().y), float(s.Center().z)], "volume": float(v)}
            for s, v in zip(solids, solid_volumes)
        ]
    # surface bodies (曲面): what a surface reference ({"kind": "surface", "center", "area"}) needs
    from shincad.kernel.surfaces import list_surface_bodies

    surfaces = list_surface_bodies(shape)
    if surfaces:
        summary["surfaces"] = [
            {"center": [float(c) for c in info.center], "area": float(info.area), "closed": info.closed}
            for info in surfaces
        ]
    return summary
