"""VTK display of the 3D sketch being edited: curves, points, selection, preview, plane triad and relation labels."""

from __future__ import annotations

import math

from shincad.gui import vtk_api as vtk
from shincad.gui.sketch.render import BLACK, BLUE, GREY, ORANGE, RED, Layer
from shincad.sketch3d.model import DIMENSION_TYPES, CONSTRAINT3_SPECS, Sketch3D

Vec3 = tuple[float, float, float]
Color = tuple[float, float, float]

HOVER: Color = (1.0, 0.75, 0.30)
PREVIEW: Color = (0.1, 0.6, 0.2)
AXIS_COLORS: tuple[Color, Color, Color] = ((0.85, 0.1, 0.1), (0.1, 0.65, 0.15), (0.15, 0.25, 0.9))
GRID_COLOR: Color = (0.55, 0.62, 0.8)
DIM_COLOR: Color = (0.0, 0.38, 0.12)
#: normal axis index of the three cursor planes: XY, YZ, ZX
PLANE_NORMALS = (2, 0, 1)
PLANE_NAMES = ("XY", "YZ", "ZX")
LABEL_FONT_SIZE = 14
#: Short tags drawn next to the entities that carry a relation.
RELATION_TAGS = {
    "along_x": "X", "along_y": "Y", "along_z": "Z", "parallel": "∥", "perpendicular": "⊥", "coincident": "●",
    "fixed": "固", "equal": "=",
}


def _add(a: Vec3, b: Vec3, k: float = 1.0) -> Vec3:
    return (a[0] + b[0] * k, a[1] + b[1] * k, a[2] + b[2] * k)


def _mid(points: list[Vec3]) -> Vec3:
    """A point in the middle of a polyline (its middle vertex)."""
    return points[len(points) // 2]


class Sketch3DRenderer:
    """Draws one 3D sketch session into the main renderer; ``remove`` takes every actor out again."""

    def __init__(self, renderer: vtk.vtkRenderer) -> None:
        self.renderer = renderer
        self.geometry = Layer(renderer, BLUE, line_width=2.5)
        self.construction = Layer(renderer, GREY, line_width=1.5)
        self.selected = Layer(renderer, ORANGE, line_width=4.0)
        self.hover = Layer(renderer, HOVER, line_width=4.0)
        self.conflict = Layer(renderer, RED, line_width=4.0)
        self.preview = Layer(renderer, PREVIEW, line_width=2.0)
        self.points = Layer(renderer, BLUE, line_width=1.0, point_size=8.0)
        self.sel_points = Layer(renderer, ORANGE, line_width=1.0, point_size=11.0)
        self.hover_points = Layer(renderer, HOVER, line_width=1.0, point_size=11.0)
        self.snap = Layer(renderer, PREVIEW, line_width=1.0, point_size=12.0)
        self.grid = Layer(renderer, GRID_COLOR, line_width=1.0)
        self.axes = [Layer(renderer, color, line_width=1.5) for color in AXIS_COLORS]
        self.active_axes = [Layer(renderer, color, line_width=3.5) for color in AXIS_COLORS]
        self._layers = [
            self.grid, self.geometry, self.construction, self.points, self.selected, self.sel_points,
            self.hover, self.hover_points, self.conflict, self.preview, self.snap, *self.axes, *self.active_axes,
        ]
        self._labels: list[vtk.vtkBillboardTextActor3D] = []

    # -- labels -----------------------------------------------------------------------------------

    def _label(self, index: int) -> vtk.vtkBillboardTextActor3D:
        while len(self._labels) <= index:
            actor = vtk.vtkBillboardTextActor3D()
            prop = actor.GetTextProperty()
            prop.SetFontSize(LABEL_FONT_SIZE)
            prop.SetJustificationToCentered()
            prop.SetVerticalJustificationToCentered()
            prop.BoldOn()
            actor.PickableOff()
            self.renderer.AddActor(actor)
            self._labels.append(actor)
        return self._labels[index]

    def _set_labels(self, items: list[tuple[Vec3, str, Color]]) -> None:
        for index, (position, text, color) in enumerate(items):
            actor = self._label(index)
            actor.SetInput(text)
            actor.SetPosition(*position)
            actor.GetTextProperty().SetColor(*color)
            actor.SetVisibility(True)
        for actor in self._labels[len(items):]:
            actor.SetVisibility(False)

    def remove(self) -> None:
        for layer in self._layers:
            layer.remove()
        for actor in self._labels:
            self.renderer.RemoveActor(actor)
        self._labels.clear()

    # -- update -----------------------------------------------------------------------------------

    def update(
        self,
        sketch: Sketch3D,
        *,
        selection: set[str],
        hover: str | None,
        preview: list[list[Vec3]],
        cursor: Vec3 | None,
        plane: int,
        unit: float,
        conflicts: set[str],
        fully_defined: bool,
        snap: Vec3 | None,
        show_relations: bool = True,
    ) -> None:
        """``unit`` is the length of 1 pixel in mm near the cursor (sizes of the triad, label offsets)."""
        base = BLACK if fully_defined else BLUE
        self.geometry.set_color(base)
        self.points.set_color(base)
        normal: list[list[Vec3]] = []
        construction: list[list[Vec3]] = []
        chosen: list[list[Vec3]] = []
        hovered: list[list[Vec3]] = []
        bad: list[list[Vec3]] = []
        bad_refs = {ref for c in sketch.constraints.values() if c.id in conflicts for ref in c.refs}
        curve_polys: dict[str, list[Vec3]] = {}
        try:
            curves = sketch.curves(include_construction=True)
        except Exception:  # noqa: BLE001  (a degenerate spline must not break the editor)
            curves = []
        for curve in curves:
            curve_polys[curve.id] = curve.polyline
            if curve.id in selection:
                chosen.append(curve.polyline)
            elif curve.id == hover:
                hovered.append(curve.polyline)
            elif curve.id in bad_refs:
                bad.append(curve.polyline)
            else:
                (construction if curve.construction else normal).append(curve.polyline)
        plain: list[list[Vec3]] = []
        sel_pts: list[list[Vec3]] = []
        hover_pts: list[list[Vec3]] = []
        for point in sketch.points.values():
            entry = [point.xyz]
            if point.id in selection:
                sel_pts.append(entry)
            elif point.id == hover:
                hover_pts.append(entry)
            else:
                plain.append(entry)
        self.geometry.set_data(normal)
        self.construction.set_data(construction)
        self.selected.set_data(chosen)
        self.hover.set_data(hovered)
        self.conflict.set_data(bad)
        self.points.set_data(plain)
        self.sel_points.set_data(sel_pts)
        self.hover_points.set_data(hover_pts)
        self.preview.set_data(preview)
        self.snap.set_data([[snap]] if snap is not None else [])
        self._update_triad(cursor, plane, unit)
        self._set_labels(self._label_items(sketch, curve_polys, unit) if show_relations else [])

    def _update_triad(self, cursor: Vec3 | None, plane: int, unit: float) -> None:
        if cursor is None:
            for layer in (*self.axes, *self.active_axes, self.grid):
                layer.set_data([])
            return
        size = 60.0 * unit
        in_plane = [i for i in range(3) if i != PLANE_NORMALS[plane]]
        for axis in range(3):
            direction = [0.0, 0.0, 0.0]
            direction[axis] = 1.0
            line = [_add(cursor, tuple(direction), -size), _add(cursor, tuple(direction), size)]  # type: ignore[arg-type]
            (self.active_axes if axis in in_plane else self.axes)[axis].set_data([line])
            (self.axes if axis in in_plane else self.active_axes)[axis].set_data([])
        u, v = in_plane
        eu, ev = [0.0] * 3, [0.0] * 3
        eu[u], ev[v] = 1.0, 1.0
        half = size * 1.6
        corners = [
            _add(_add(cursor, tuple(eu), -half), tuple(ev), -half), _add(_add(cursor, tuple(eu), half), tuple(ev), -half),
            _add(_add(cursor, tuple(eu), half), tuple(ev), half), _add(_add(cursor, tuple(eu), -half), tuple(ev), half),
        ]  # type: ignore[arg-type]
        self.grid.set_data([[*corners, corners[0]]])

    def _label_items(self, sketch: Sketch3D, polys: dict[str, list[Vec3]], unit: float) -> list[tuple[Vec3, str, Color]]:
        items: list[tuple[Vec3, str, Color]] = []
        lift = (0.0, 0.0, 14.0 * unit)

        def anchor(ref: str) -> Vec3 | None:
            if ref in sketch.points:
                return sketch.points[ref].xyz
            poly = polys.get(ref)
            return _mid(poly) if poly else None

        for c in sketch.constraints.values():
            anchors = [a for a in (anchor(r) for r in c.refs) if a is not None]
            if not anchors:
                continue
            centre = tuple(sum(a[i] for a in anchors) / len(anchors) for i in range(3))
            spot = _add(centre, lift)  # type: ignore[arg-type]
            if c.type in DIMENSION_TYPES:
                prefix = {"coord_x": "X=", "coord_y": "Y=", "coord_z": "Z="}.get(c.type, "")
                items.append((spot, f"{prefix}{c.value:g}", DIM_COLOR))
            else:
                items.append((spot, RELATION_TAGS.get(c.type, CONSTRAINT3_SPECS[c.type].label), (0.45, 0.1, 0.5)))
        return items


def pixel_size(renderer: vtk.vtkRenderer, point: Vec3) -> float:
    """Length (mm) of one display pixel at ``point``'s depth."""
    renderer.SetWorldPoint(point[0], point[1], point[2], 1.0)
    renderer.WorldToDisplay()
    x, y, z = renderer.GetDisplayPoint()

    def world(px: float, py: float) -> Vec3:
        renderer.SetDisplayPoint(px, py, z)
        renderer.DisplayToWorld()
        wx, wy, wz, ww = renderer.GetWorldPoint()
        return (wx / ww, wy / ww, wz / ww) if ww else (wx, wy, wz)

    a, b = world(x, y), world(x + 1.0, y)
    return max(math.dist(a, b), 1e-9)
