"""VTK display of sketch geometry.

``SketchRenderer`` draws the sketch being edited: geometry, points, selection,
tool preview, snap indicator, origin marker, dimensions (extension lines, arrows,
text) and the constraint glyphs, which are the GUI icon SVGs rasterised into
textured quads. ``SketchWireDisplay`` draws stored sketches as plain wire geometry
in the 3D view.
"""

from __future__ import annotations

import math

import numpy as np
from shincad.gui import vtk_api as vtk
from PySide6.QtGui import QColor, QImage
from vtkmodules.util import numpy_support

from shincad.gui import icons
from shincad.gui.sketch import dimensioning
from shincad.gui.sketch.geometry2d import Vec2, arc_polyline, circle_polyline, entity_polyline, entity_polylines, xy
from shincad.gui.sketch.tools import Hint, Tool
from shincad.gui.sketch.workspace import LINK_PREFIX, SketchWorkspace
from shincad.sketch.model import Arc, Circle, Ellipse, Line, Point, Sketch, Spline, Text
from shincad.sketch.plane import SketchPlane

Color = tuple[float, float, float]

BLUE: Color = (0.10, 0.25, 0.95)
BLACK: Color = (0.0, 0.0, 0.0)
ORANGE: Color = (1.0, 0.55, 0.0)
HOVER: Color = (1.0, 0.75, 0.30)
RED: Color = (0.9, 0.05, 0.05)
GREY: Color = (0.35, 0.35, 0.40)
GREEN: Color = (0.0, 0.6, 0.15)
#: The snap glyph (origin, point, midpoint, on-edge, grid): SolidWorks draws it yellow.
YELLOW: Color = (1.0, 0.78, 0.0)
#: Linked external references (model geometry): dashed dark purple.
PURPLE: Color = (0.42, 0.10, 0.55)
GRID: Color = (0.80, 0.82, 0.87)
#: Block instances (區塊).
TEAL: Color = (0.0, 0.55, 0.55)
#: Most grid lines drawn at once (a very large view just shows a coarser grid).
MAX_GRID_LINES = 240
WIRE: Color = (0.05, 0.35, 0.75)

#: Colours of drawn dimensions by state.
DIM_COLORS: dict[str, Color] = {
    "normal": (0.0, 0.38, 0.12),
    "selected": ORANGE,
    "conflict": RED,
    "reference": (0.5, 0.5, 0.55),
    "preview": (0.2, 0.3, 0.9),
}
#: Background of a constraint glyph by state (RGBA).
GLYPH_BACKGROUNDS = {
    "normal": (255, 255, 255, 235),
    "selected": (255, 214, 150, 250),
    "conflict": (255, 180, 180, 250),
}
GLYPH_PX = 20.0
GLYPH_TEXTURE_PX = 48

DASH_PX = 8.0
GAP_PX = 5.0
SNAP_HALF_PX = 6.0
LABEL_FONT_SIZE = 15


def dash_polyline(points: list[Vec2], dash: float, gap: float) -> list[list[Vec2]]:
    """Split a polyline into dashes of length ``dash`` separated by ``gap``."""
    pieces: list[list[Vec2]] = []
    current: list[Vec2] = []
    drawing = True
    remaining = dash
    for a, b in zip(points, points[1:]):
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        if length == 0.0:
            continue
        travelled = 0.0
        if drawing and not current:
            current = [a]
        while length - travelled > remaining:
            travelled += remaining
            t = travelled / length
            point = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
            if drawing:
                current.append(point)
                pieces.append(current)
                current = []
            else:
                current = [point]
            drawing = not drawing
            remaining = dash if drawing else gap
        remaining -= length - travelled
        if drawing:
            current.append(b)
    if drawing and len(current) > 1:
        pieces.append(current)
    return pieces


class Layer:
    """One polydata actor drawing polylines and/or points in a single colour."""

    def __init__(
        self,
        renderer: vtk.vtkRenderer,
        color: Color,
        *,
        line_width: float = 2.0,
        point_size: float = 0.0,
        offset: bool = True,
    ) -> None:
        self.renderer = renderer
        self.poly = vtk.vtkPolyData()
        self.mapper = vtk.vtkPolyDataMapper()
        self.mapper.SetInputData(self.poly)
        if offset:
            self.mapper.SetResolveCoincidentTopologyToPolygonOffset()
            self.mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-2.0, -2.0)
            self.mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-2.0, -2.0)
        self.actor = vtk.vtkActor()
        self.actor.SetMapper(self.mapper)
        self.actor.PickableOff()
        # Like the datum actors: not part of the model's depth range.
        self.actor.UseBoundsOff()
        prop = self.actor.GetProperty()
        prop.SetColor(*color)
        prop.SetLineWidth(line_width)
        prop.SetLighting(False)
        if point_size > 0.0:
            prop.SetPointSize(point_size)
            prop.SetRenderPointsAsSpheres(True)
        self._point_mode = point_size > 0.0
        renderer.AddActor(self.actor)

    def set_color(self, color: Color) -> None:
        self.actor.GetProperty().SetColor(*color)

    def set_data(self, polylines: list[list[tuple[float, float, float]]]) -> None:
        points = vtk.vtkPoints()
        cells = vtk.vtkCellArray()
        for polyline in polylines:
            if not polyline:
                continue
            first = points.GetNumberOfPoints()
            for x, y, z in polyline:
                points.InsertNextPoint(x, y, z)
            ids = list(range(first, first + len(polyline)))
            if self._point_mode:
                for i in ids:
                    cells.InsertNextCell(1)
                    cells.InsertCellPoint(i)
            elif len(ids) > 1:
                cells.InsertNextCell(len(ids))
                for i in ids:
                    cells.InsertCellPoint(i)
        self.poly = vtk.vtkPolyData()
        self.poly.SetPoints(points)
        if self._point_mode:
            self.poly.SetVerts(cells)
        else:
            self.poly.SetLines(cells)
        self.mapper.SetInputData(self.poly)
        self.actor.SetVisibility(points.GetNumberOfPoints() > 0)

    def remove(self) -> None:
        self.renderer.RemoveActor(self.actor)


class FillLayer:
    """One actor drawing filled triangles (dimension arrowheads) in a single colour."""

    def __init__(self, renderer: vtk.vtkRenderer, color: Color) -> None:
        self.renderer = renderer
        self.mapper = vtk.vtkPolyDataMapper()
        self.mapper.SetResolveCoincidentTopologyToPolygonOffset()
        self.mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-3.0, -3.0)
        self.actor = vtk.vtkActor()
        self.actor.SetMapper(self.mapper)
        self.actor.PickableOff()
        self.actor.UseBoundsOff()
        self.actor.GetProperty().SetColor(*color)
        self.actor.GetProperty().SetLighting(False)
        self.actor.SetVisibility(False)
        renderer.AddActor(self.actor)

    def set_triangles(self, triangles: list[list[tuple[float, float, float]]]) -> None:
        points = vtk.vtkPoints()
        cells = vtk.vtkCellArray()
        for triangle in triangles:
            first = points.GetNumberOfPoints()
            for x, y, z in triangle:
                points.InsertNextPoint(x, y, z)
            cells.InsertNextCell(3)
            for i in range(first, first + 3):
                cells.InsertCellPoint(i)
        poly = vtk.vtkPolyData()
        poly.SetPoints(points)
        poly.SetPolys(cells)
        self.mapper.SetInputData(poly)
        self.actor.SetVisibility(len(triangles) > 0)

    def remove(self) -> None:
        self.renderer.RemoveActor(self.actor)


_TEXTURES: dict[tuple[str, str], vtk.vtkTexture] = {}


def glyph_texture(icon_name: str, state: str) -> vtk.vtkTexture:
    """Textured-quad image of an icon on a state-coloured plate (cached per icon and state)."""
    key = (icon_name, state)
    texture = _TEXTURES.get(key)
    if texture is None:
        image = icons.render_image(icon_name, GLYPH_TEXTURE_PX, background=QColor(*GLYPH_BACKGROUNDS[state]))
        image = image.convertToFormat(QImage.Format.Format_RGBA8888)
        size = image.width()
        array = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(size, image.bytesPerLine() // 4, 4)[:, :size]
        flipped = np.ascontiguousarray(array[::-1])  # VTK images start at the bottom row
        data = vtk.vtkImageData()
        data.SetDimensions(size, size, 1)
        data.GetPointData().SetScalars(numpy_support.numpy_to_vtk(flipped.reshape(-1, 4), deep=True, array_type=vtk.VTK_UNSIGNED_CHAR))
        data.GetPointData().GetScalars().SetNumberOfComponents(4)
        texture = vtk.vtkTexture()
        texture.SetInputData(data)
        texture.SetInterpolate(True)
        texture.SetColorModeToDirectScalars()
        _TEXTURES[key] = texture
    return texture


class GlyphSprite:
    """A screen-sized textured quad lying in the sketch plane."""

    def __init__(self, renderer: vtk.vtkRenderer) -> None:
        self.renderer = renderer
        self.poly = vtk.vtkPolyData()
        points = vtk.vtkPoints()
        for _ in range(4):
            points.InsertNextPoint(0.0, 0.0, 0.0)
        cells = vtk.vtkCellArray()
        cells.InsertNextCell(4)
        for i in range(4):
            cells.InsertCellPoint(i)
        self.poly.SetPoints(points)
        self.poly.SetPolys(cells)
        tcoords = vtk.vtkFloatArray()
        tcoords.SetNumberOfComponents(2)
        for u, v in ((0, 0), (1, 0), (1, 1), (0, 1)):
            tcoords.InsertNextTuple2(u, v)
        self.poly.GetPointData().SetTCoords(tcoords)
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(self.poly)
        mapper.SetResolveCoincidentTopologyToPolygonOffset()
        mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-4.0, -4.0)
        self.actor = vtk.vtkActor()
        self.actor.SetMapper(mapper)
        self.actor.PickableOff()
        self.actor.UseBoundsOff()
        self.actor.GetProperty().SetLighting(False)
        self.actor.ForceTranslucentOn()
        self.actor.SetVisibility(False)
        renderer.AddActor(self.actor)
        self._shown: tuple[str, str] | None = None

    def show(self, corners: list[tuple[float, float, float]], icon_name: str, state: str) -> None:
        points = self.poly.GetPoints()
        for i, (x, y, z) in enumerate(corners):
            points.SetPoint(i, x, y, z)
        points.Modified()
        self.poly.Modified()
        if self._shown != (icon_name, state):
            self.actor.SetTexture(glyph_texture(icon_name, state))
            self._shown = (icon_name, state)
        self.actor.SetVisibility(True)

    def hide(self) -> None:
        self.actor.SetVisibility(False)

    def remove(self) -> None:
        self.renderer.RemoveActor(self.actor)


class PictureSprite(GlyphSprite):
    """A sketch picture (草圖圖片): the stored image on a quad lying in the sketch plane."""

    def __init__(self, renderer: vtk.vtkRenderer) -> None:
        super().__init__(renderer)
        self._key: object = None

    def show_picture(self, corners: list[tuple[float, float, float]], record: dict) -> bool:
        points = self.poly.GetPoints()
        for i, (x, y, z) in enumerate(corners):
            points.SetPoint(i, x, y, z)
        points.Modified()
        self.poly.Modified()
        key = (record["format"], hash(record["data"]))
        if self._key != key:
            texture = picture_texture(record)
            if texture is None:
                self.actor.SetVisibility(False)
                return False
            self.actor.SetTexture(texture)
            self._key = key
        self.actor.GetProperty().SetOpacity(float(record["opacity"]))
        self.actor.SetVisibility(True)
        return True


def picture_texture(record: dict) -> "vtk.vtkTexture | None":
    """The vtk texture of a stored picture (None when Qt cannot decode it)."""
    import base64

    image = QImage.fromData(base64.b64decode(record["data"]))
    if image.isNull():
        return None
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    width, height = image.width(), image.height()
    array = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(height, image.bytesPerLine() // 4, 4)[:, :width]
    flipped = np.ascontiguousarray(array[::-1])
    data = vtk.vtkImageData()
    data.SetDimensions(width, height, 1)
    scalars = numpy_support.numpy_to_vtk(flipped.reshape(-1, 4), deep=True, array_type=vtk.VTK_UNSIGNED_CHAR)
    scalars.SetNumberOfComponents(4)
    data.GetPointData().SetScalars(scalars)
    texture = vtk.vtkTexture()
    texture.SetInputData(data)
    texture.SetInterpolate(True)
    texture.SetColorModeToDirectScalars()
    return texture


def _arrow_triangle(tip: Vec2, direction: Vec2, size: float) -> list[Vec2]:
    base = (tip[0] - direction[0] * size, tip[1] - direction[1] * size)
    half = 0.32 * size
    normal = (-direction[1] * half, direction[0] * half)
    return [tip, (base[0] + normal[0], base[1] + normal[1]), (base[0] - normal[0], base[1] - normal[1])]


def _square(center: Vec2, half: float) -> list[Vec2]:
    x, y = center
    return [(x - half, y - half), (x + half, y - half), (x + half, y + half), (x - half, y + half), (x - half, y - half)]


def _diamond(center: Vec2, half: float) -> list[Vec2]:
    x, y = center
    return [(x - half, y), (x, y - half), (x + half, y), (x, y + half), (x - half, y)]


def _geometry_polyline(geometry: tuple) -> list[Vec2]:
    """Polyline of a projected external geometry (``("line", a, b)``, ``("circle", c, r)``, ``("arc", c, s, e)``)."""
    kind = geometry[0]
    if kind == "line":
        return [geometry[1], geometry[2]]
    if kind == "circle":
        return circle_polyline(geometry[1], geometry[2])
    return arc_polyline(geometry[1], geometry[2], geometry[3])


def _ring(center: Vec2, radius: float) -> list[Vec2]:
    return [
        (center[0] + radius * math.cos(2 * math.pi * i / 24), center[1] + radius * math.sin(2 * math.pi * i / 24))
        for i in range(25)
    ]


class SketchRenderer:
    """Draws one editing session into the scene's renderer."""

    def __init__(self, renderer: vtk.vtkRenderer, plane: SketchPlane) -> None:
        self.renderer = renderer
        self.plane = plane
        self._depth = 0.0
        self.grid = Layer(renderer, GRID, line_width=1.0)
        self.geometry = Layer(renderer, BLUE, line_width=2.5)
        self.construction = Layer(renderer, GREY, line_width=1.5)
        self.external = Layer(renderer, PURPLE, line_width=2.0)
        self.external_points = Layer(renderer, PURPLE, point_size=7.0)
        self.points = Layer(renderer, BLUE, point_size=7.0)
        self.blocks = Layer(renderer, TEAL, line_width=2.5)
        self.selected = Layer(renderer, ORANGE, line_width=3.5)
        self.selected_points = Layer(renderer, ORANGE, point_size=9.0)
        self.hover = Layer(renderer, HOVER, line_width=3.5)
        self.conflict = Layer(renderer, RED, line_width=3.0)
        self.preview = Layer(renderer, GREY, line_width=1.5)
        self.hint = Layer(renderer, GREEN, line_width=2.0)
        self.snap_hint = Layer(renderer, YELLOW, line_width=3.5)
        self.origin = Layer(renderer, (0.55, 0.1, 0.1), line_width=1.5)
        self.dim_lines = {key: Layer(renderer, color, line_width=1.5) for key, color in DIM_COLORS.items()}
        self.dim_fills = {key: FillLayer(renderer, color) for key, color in DIM_COLORS.items()}
        self._layers = [
            self.grid, self.geometry, self.construction, self.external, self.external_points,
            self.points, self.blocks, self.selected, self.selected_points,
            self.hover, self.conflict, self.preview, self.hint, self.snap_hint, self.origin,
            *self.dim_lines.values(),
        ]
        self._labels: list[vtk.vtkBillboardTextActor3D] = []
        self._sprites: list[GlyphSprite] = []
        self._pictures: dict[str, PictureSprite] = {}
        self.info_actor = self._make_text_actor()
        self.info_actor.GetTextProperty().SetColor(*(0.1, 0.1, 0.1))
        self.info_actor.GetTextProperty().SetJustificationToLeft()
        self.info_actor.SetVisibility(False)

    # -- helpers ----------------------------------------------------------------------

    def _p3(self, point: Vec2) -> tuple[float, float, float]:
        x, y, z = self.plane.to_3d(point[0], point[1])
        nx, ny, nz = self.plane.normal
        return (x + nx * self._depth, y + ny * self._depth, z + nz * self._depth)

    def _lines3(self, polylines: list[list[Vec2]]) -> list[list[tuple[float, float, float]]]:
        return [[self._p3(point) for point in polyline] for polyline in polylines]

    def _make_text_actor(self) -> vtk.vtkBillboardTextActor3D:
        actor = vtk.vtkBillboardTextActor3D()
        actor.GetTextProperty().SetFontSize(LABEL_FONT_SIZE)
        actor.GetTextProperty().SetJustificationToCentered()
        actor.GetTextProperty().SetVerticalJustificationToCentered()
        actor.GetTextProperty().BoldOn()
        actor.PickableOff()
        self.renderer.AddActor(actor)
        return actor

    def remove(self) -> None:
        for layer in self._layers:
            layer.remove()
        for fill in self.dim_fills.values():
            fill.remove()
        for label in self._labels:
            self.renderer.RemoveActor(label)
        self._labels.clear()
        for sprite in self._sprites:
            sprite.remove()
        self._sprites.clear()
        for picture in self._pictures.values():
            picture.remove()
        self._pictures.clear()
        self.renderer.RemoveActor(self.info_actor)

    # -- drawing ----------------------------------------------------------------------

    def update(
        self,
        ws: SketchWorkspace,
        tool: Tool | None,
        mm_per_px: float,
        view: tuple[float, float, float, float] | None = None,
    ) -> None:
        # A hair towards the camera keeps the sketch above faces lying in its plane.
        self._depth = 0.5 * mm_per_px
        sketch = ws.sketch
        base = BLACK if ws.fully_defined else BLUE
        self.geometry.set_color(base)
        self.points.set_color(base)
        conflicts = ws.conflicting
        bad_entities = {ref for c in sketch.constraints if c.id in conflicts for ref in c.refs}
        selected = set(ws.selection) | set(tool.highlight() if tool is not None else [])
        hover = ws.hover
        # Linked converted entities (轉換圖元) are ordinary geometry: only pure references are purple.
        members = sketch.reference_members()
        normal: list[list[Vec2]] = []
        construction: list[list[Vec2]] = []
        external_lines: list[list[Vec2]] = []
        external_points: list[Vec2] = []
        sel_lines: list[list[Vec2]] = []
        hover_lines: list[list[Vec2]] = []
        bad_lines: list[list[Vec2]] = []
        plain_points: list[Vec2] = []
        sel_points: list[Vec2] = []
        for entity_id, entity in sketch.entities.items():
            if isinstance(entity, Point):
                if entity_id in selected or entity_id == hover:
                    sel_points.append((entity.x, entity.y))
                else:
                    (external_points if entity_id in members else plain_points).append((entity.x, entity.y))
                continue
            polylines = entity_polylines(sketch, entity_id)  # text has one per glyph contour
            if entity_id in selected:
                sel_lines.extend(polylines)
            elif entity_id == hover:
                hover_lines.extend(polylines)
            elif entity_id in bad_entities:
                bad_lines.extend(polylines)
            elif entity_id in members:
                for polyline in polylines:
                    external_lines.extend(dash_polyline(polyline, DASH_PX * mm_per_px, GAP_PX * mm_per_px))
            elif entity.construction:
                for polyline in polylines:
                    construction.extend(dash_polyline(polyline, DASH_PX * mm_per_px, GAP_PX * mm_per_px))
            else:
                normal.extend(polylines)
        for spline in sketch.splines:  # tangent handles: a dashed line from the through-point
            for index, handle in enumerate(spline.tangents):
                if handle and handle in sketch.entities and spline.points[index] in sketch.entities:
                    a, b = xy(sketch, spline.points[index]), xy(sketch, handle)
                    construction.extend(dash_polyline([a, b], DASH_PX * mm_per_px, GAP_PX * mm_per_px))
        self._update_blocks(ws, selected, sel_lines)
        self._update_pictures(ws, mm_per_px)
        self.geometry.set_data(self._lines3(normal))
        self.construction.set_data(self._lines3(construction))
        self.external.set_data(self._lines3(external_lines))
        self.external_points.set_data([[self._p3(p)] for p in external_points])
        candidate = ws.hover_external
        if candidate is not None:  # model geometry offered under the pointer
            if candidate.kind == "point":
                sel_points.append(candidate.geometry[1])
            else:
                hover_lines.append(_geometry_polyline(candidate.geometry))
        self.selected.set_data(self._lines3(sel_lines))
        self.hover.set_data(self._lines3(hover_lines))
        self.conflict.set_data(self._lines3(bad_lines))
        self.points.set_data([[self._p3(p)] for p in plain_points])
        self.selected_points.set_data([[self._p3(p)] for p in sel_points])
        self.preview.set_data(self._lines3(tool.preview() if tool is not None else []))
        self._update_hint(tool.hint() if tool is not None else None, mm_per_px)
        self._update_info(tool, mm_per_px)
        size = 8.0 * mm_per_px
        self.origin.set_data(self._lines3([[(-size, 0.0), (size, 0.0)], [(0.0, -size), (0.0, size)]]))
        self._update_grid(ws, view)
        self._update_annotations(ws, tool, mm_per_px)

    def _update_blocks(self, ws: SketchWorkspace, selected: set[str], sel_lines: list[list[Vec2]]) -> None:
        """Block instances are drawn as their expanded geometry; a selected instance (or its anchor) is orange."""
        sketch = ws.sketch
        lines: list[list[Vec2]] = []
        if sketch.instances:
            expanded = sketch.expanded()
            chosen = {i for i, rec in sketch.instances.items() if i in selected or rec["anchor"] in selected}
            for entity_id, entity in expanded.entities.items():
                if "~" not in entity_id or isinstance(entity, Point):
                    continue
                target = sel_lines if entity_id.split("~", 1)[0] in chosen else lines
                target.extend(entity_polylines(expanded, entity_id))
        self.blocks.set_data(self._lines3(lines))

    def _update_pictures(self, ws: SketchWorkspace, mm_per_px: float) -> None:
        pictures = ws.sketch.pictures
        for gone in [k for k in self._pictures if k not in pictures]:
            self._pictures.pop(gone).remove()
        saved = self._depth
        self._depth = 0.25 * mm_per_px  # in front of faces lying in the plane, behind the sketch geometry
        try:
            for picture_id, record in pictures.items():
                sprite = self._pictures.get(picture_id)
                if sprite is None:
                    sprite = self._pictures[picture_id] = PictureSprite(self.renderer)
                if not record.get("visible", True):
                    sprite.hide()
                    continue
                half_w, half_h = record["width"] / 2.0, record["height"] / 2.0
                cos, sin = math.cos(math.radians(record["angle"])), math.sin(math.radians(record["angle"]))
                corners = [
                    self._p3((record["x"] + cos * dx - sin * dy, record["y"] + sin * dx + cos * dy))
                    for dx, dy in ((-half_w, -half_h), (half_w, -half_h), (half_w, half_h), (-half_w, half_h))
                ]
                sprite.show_picture(corners, record)
        finally:
            self._depth = saved

    def _update_grid(self, ws: SketchWorkspace, view: tuple[float, float, float, float] | None) -> None:
        if not ws.grid_visible or view is None or ws.grid_spacing <= 0.0:
            self.grid.set_data([])
            return
        step = ws.grid_spacing
        x0, y0, x1, y1 = view
        lines: list[list[Vec2]] = []
        kx, ky = math.ceil(x0 / step), math.ceil(y0 / step)
        if (x1 - x0) / step + (y1 - y0) / step > MAX_GRID_LINES:
            self.grid.set_data([])
            return
        k = kx
        while k * step <= x1:
            lines.append([(k * step, y0), (k * step, y1)])
            k += 1
        k = ky
        while k * step <= y1:
            lines.append([(x0, k * step), (x1, k * step)])
            k += 1
        self.grid.set_data(self._lines3(lines))

    def _update_info(self, tool: Tool | None, mm_per_px: float) -> None:
        info = tool.info() if tool is not None else None
        if info is None:
            self.info_actor.SetVisibility(False)
            return
        text, position = info
        self.info_actor.SetInput(text)
        self.info_actor.SetVisibility(True)
        self.info_actor.SetPosition(*self._p3((position[0] + 16.0 * mm_per_px, position[1] - 16.0 * mm_per_px)))

    def _update_hint(self, hint: Hint | None, mm_per_px: float) -> None:
        if hint is None:
            self.hint.set_data([])
            self.snap_hint.set_data([])
            return
        half = SNAP_HALF_PX * mm_per_px
        x, y = hint.xy
        snap_shapes: list[list[Vec2]] = []
        shapes: list[list[Vec2]] = []
        if hint.kind == "origin":
            # a ring round a small square: the sketch origin, the first thing most sketches start from
            snap_shapes = [_ring(hint.xy, half * 1.3), _square(hint.xy, half * 0.35)]
        elif hint.kind == "midpoint":
            snap_shapes = [[(x - half, y - half), (x + half, y - half), (x, y + half), (x - half, y - half)]]
        elif hint.kind == "edge":
            snap_shapes = [[(x - half, y - half), (x + half, y + half), (x, y), (x - half, y + half), (x + half, y - half)]]
        elif hint.kind == "grid":
            snap_shapes = [[(x - half, y), (x + half, y), (x, y), (x, y - half), (x, y + half)]]
        elif hint.kind in ("horizontal", "vertical"):
            shapes = [_diamond(hint.xy, half)]
        else:
            snap_shapes = [_square(hint.xy, half)]
        if hint.guide is not None:
            shapes.append(list(hint.guide))
        self.hint.set_data(self._lines3(shapes))
        self.snap_hint.set_data(self._lines3(snap_shapes))

    def _glyph_corners(self, center: Vec2, half: float) -> list[tuple[float, float, float]]:
        x, y = center
        return [self._p3((x - half, y - half)), self._p3((x + half, y - half)), self._p3((x + half, y + half)), self._p3((x - half, y + half))]

    def _update_annotations(self, ws: SketchWorkspace, tool: Tool | None, mm_per_px: float) -> None:
        """Dimensions (lines, arrowheads, text) and constraint glyph sprites."""
        labels = ws.labels(mm_per_px)
        selected = set(ws.selection)
        lines: dict[str, list[list[Vec2]]] = {key: [] for key in DIM_COLORS}
        triangles: dict[str, list[list[Vec2]]] = {key: [] for key in DIM_COLORS}
        texts: list[tuple[str, Vec2, Color]] = []
        glyphs: list[tuple[str, Vec2, str]] = []

        def add_shape(shape: dimensioning.DimShape, key: str) -> None:
            lines[key].extend(list(polyline) for polyline in shape.lines)
            triangles[key].extend(_arrow_triangle(tip, direction, shape.arrow_size) for tip, direction in shape.arrows)
            texts.append((shape.text, shape.text_pos, DIM_COLORS[key]))

        for label in labels:
            owner = label.constraint_id.removeprefix(LINK_PREFIX)
            active = label.constraint_id in selected or label.constraint_id == ws.hover or (
                owner != label.constraint_id and owner in selected
            )
            if label.shape is not None:
                if label.conflicting:
                    key = "conflict"
                elif active:
                    key = "selected"
                elif label.reference:
                    key = "reference"
                else:
                    key = "normal"
                add_shape(label.shape, key)
            else:
                state = "conflict" if label.conflicting else "selected" if active else "normal"
                glyphs.append((label.glyph or "", label.position, state))
        spec = getattr(tool, "spec", None) if tool is not None else None
        cursor = getattr(tool, "cursor", None) if tool is not None else None
        if spec is not None and cursor is not None:
            try:
                text = dimensioning.spec_text(spec, ws.units)
                add_shape(dimensioning.layout(ws.sketch, spec.type, spec.refs, cursor, text, mm_per_px, spec.conditions), "preview")
            except dimensioning.DimensionError:
                pass
        for key in DIM_COLORS:
            self.dim_lines[key].set_data(self._lines3(lines[key]))
            self.dim_fills[key].set_triangles([[self._p3(point) for point in tri] for tri in triangles[key]])

        while len(self._labels) < len(texts):
            self._labels.append(self._make_text_actor())
        for index, actor in enumerate(self._labels):
            if index >= len(texts):
                actor.SetVisibility(False)
                continue
            text, position, color = texts[index]
            actor.SetVisibility(True)
            actor.SetInput(text)
            actor.SetPosition(*self._p3(position))
            actor.GetTextProperty().SetColor(*color)

        while len(self._sprites) < len(glyphs):
            self._sprites.append(GlyphSprite(self.renderer))
        half = 0.5 * GLYPH_PX * mm_per_px
        for index, sprite in enumerate(self._sprites):
            if index >= len(glyphs):
                sprite.hide()
                continue
            name, position, state = glyphs[index]
            sprite.show(self._glyph_corners(position, half), name, state)


def sketch_wire_polylines(data: dict) -> list[list[tuple[float, float, float]]]:
    """3D polylines of every line, circle and arc of stored sketch ``data`` (``[]`` if invalid)."""
    if isinstance(data, dict) and data.get("dim") == 3:  # a 3D sketch (Wave AC)
        try:
            from shincad.sketch3d.model import Sketch3D

            return Sketch3D.from_dict(data).polylines()
        except Exception:  # noqa: BLE001
            return []
    try:
        sketch = Sketch.from_dict(data).expanded()
    except Exception:  # noqa: BLE001  (a broken sketch must not break the view)
        return []
    polylines = []
    references = sketch.reference_members()  # model references are not part of the sketch's own wire
    axes = {a for e in sketch.ellipses for a in (e.major_axis, e.minor_axis) if a}
    for entity_id, entity in sketch.entities.items():
        if isinstance(entity, (Line, Circle, Arc, Spline, Ellipse, Text)) and entity_id not in references and entity_id not in axes:
            for polyline in entity_polylines(sketch, entity_id):
                polylines.append([sketch.plane.to_3d(x, y) for x, y in polyline])
    return polylines


class SketchWireDisplay:
    """Stored sketches shown as wire geometry in the 3D view."""

    def __init__(self, renderer: vtk.vtkRenderer) -> None:
        self.renderer = renderer
        self.normal = Layer(renderer, WIRE, line_width=2.0)
        self.selected = Layer(renderer, ORANGE, line_width=3.0)

    def set_sketches(self, sketches: list[tuple[dict, bool]]) -> None:
        """``sketches``: (stored sketch dict, highlighted) pairs; invalid data is skipped."""
        normal: list[list[tuple[float, float, float]]] = []
        highlighted: list[list[tuple[float, float, float]]] = []
        for data, is_selected in sketches:
            (highlighted if is_selected else normal).extend(sketch_wire_polylines(data))
        self.normal.set_data(normal)
        self.selected.set_data(highlighted)

    def remove(self) -> None:
        self.normal.remove()
        self.selected.remove()
