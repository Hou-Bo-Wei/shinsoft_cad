"""幾何檢查 in the graphics area (Wave BE): the faulty faces and edges are drawn in red.

SolidWorks highlights the faces and edges a check found; choosing an entry of the result list brings that one into view.
Faces are red translucent patches, edges are thick red lines, each with a small tag (面 3 / 邊 7 and the kind of
fault).  Nothing here changes the document.
"""

from __future__ import annotations

import logging

import numpy as np

from shincad.gui.view_annotations import annotations_of
from shincad.kernel.analysis_check import ISSUE_KINDS
from shincad.kernel.mesh import discretize_edges, tessellate

_logger = logging.getLogger("shincad.gui")

OWNER = "geometry_check"
RED = (0.92, 0.10, 0.10)
#: A model with thousands of faults gets tags only on the first ones (the list has them all).
MAX_TAGS = 40

__all__ = ["CheckView", "OWNER"]


class CheckView:
    """Draws the issues of one :class:`CheckResult` over ``shape`` in one viewport."""

    def __init__(self, viewport) -> None:  # type: ignore[no-untyped-def]
        self.viewport = viewport
        self.notes = annotations_of(viewport)

    @property
    def shown(self) -> bool:
        return self.notes.has(OWNER)

    def show(self, shape, result) -> int:  # type: ignore[no-untyped-def]
        """Draw every face / edge issue; returns how many distinct faces and edges were drawn."""
        self.clear()
        grouped: dict[tuple[str, int], list] = {}
        for issue in result.issues:
            if issue.element in ("face", "edge") and issue.index >= 0:
                grouped.setdefault((issue.element, issue.index), []).append(issue)
        if not grouped:
            return 0
        faces, edges = shape.Faces(), shape.Edges()
        box = shape.BoundingBox()
        size = max(box.xlen, box.ylen, box.zlen, 1e-6)
        tolerance = min(max(size * 0.005, 0.005), 0.3)
        polylines = None
        drawn = 0
        for number, ((element, index), issues) in enumerate(sorted(grouped.items())):
            key = (element, index)
            if element == "face" and index < len(faces):
                try:
                    vertices, triangles = tessellate(faces[index], tolerance, 0.3)
                except Exception:  # noqa: BLE001  (an invalid face may not tessellate at all)
                    vertices, triangles = np.zeros((0, 3)), np.zeros((0, 3), dtype=int)
                self.notes.add_mesh(OWNER, vertices, triangles, RED, 0.7, key=key)
                anchor = faces[index].Center()
                anchor_point = (anchor.x, anchor.y, anchor.z)
                if len(vertices) == 0:
                    box_f = faces[index].BoundingBox()
                    anchor_point = (box_f.center.x, box_f.center.y, box_f.center.z)
                    self.notes.add_points(OWNER, [anchor_point], RED, 12.0, key=key)
            elif element == "edge" and index < len(edges):
                if polylines is None:
                    polylines = discretize_edges(shape, tolerance)
                pts = polylines[index].points
                self.notes.add_polyline(OWNER, pts, RED, 5.0, key=key, on_top=True)
                self.notes.add_points(OWNER, [pts[len(pts) // 2]], RED, 9.0, key=key)
                mid = pts[len(pts) // 2]
                anchor_point = (float(mid[0]), float(mid[1]), float(mid[2]))
            else:
                continue
            drawn += 1
            if number < MAX_TAGS:
                text = "\n".join(f"{ISSUE_KINDS.get(i.kind, i.kind)}：{i.message}" for i in issues)
                self.notes.add_label(OWNER, text, anchor_point, RED, offset=(26, -28), key=key)
        self.notes.reposition()
        return drawn

    def choose(self, element: str, index: int) -> bool:
        """Show one issue in the selection colour and bring it into view."""
        key = (element, index)
        if key not in self.notes.keys(OWNER):
            self.notes.emphasise(OWNER, None)
            return False
        self.notes.emphasise(OWNER, key)
        self.notes.frame(OWNER, key)
        return True

    def clear(self) -> None:
        if self.notes.has(OWNER):
            self.notes.clear(OWNER)

