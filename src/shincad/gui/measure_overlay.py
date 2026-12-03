"""In-view graphics of the 量測 tool: dimension-like lines with screen-sized labels, drawn over the model.

Everything is a 2D actor whose points are given in world coordinates (``vtkCoordinate`` in world space), so it is drawn
in the overlay pass: the model never hides it, labels keep their pixel size at any zoom and follow every camera move.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from shincad.gui import vtk_api as vtk
from shincad.kernel.measure_result import Graphic

Color = tuple[float, float, float]

#: Colour of every graphic role: X / Y / Z legs are red / green / blue like SolidWorks.
ROLE_COLORS: dict[str, Color] = {
    "main": (0.80, 0.0, 0.70),
    "x": (0.92, 0.10, 0.10),
    "y": (0.05, 0.68, 0.10),
    "z": (0.15, 0.30, 1.0),
    "normal": (0.0, 0.62, 0.62),
    "projected": (0.45, 0.20, 0.85),
    "angle": (0.92, 0.50, 0.0),
    "center": (0.95, 0.80, 0.0),
    "axis": (0.95, 0.80, 0.0),
    "info": (0.25, 0.25, 0.25),
}
LEG_ROLES = ("x", "y", "z")
#: vtkTextProperty font family "use the file named by SetFontFile" (the constant is not exported to Python).
VTK_FONT_FILE = 4
LABEL_FONT_PX = 15
LINE_WIDTH = 2.5
POINT_SIZE = 9.0
#: Vertical distance (pixels) between labels that sit on the same spot.
STACK_PX = 6


@lru_cache(maxsize=1)
def cjk_font_file() -> str | None:
    """A TrueType font with Chinese glyphs (VTK's built-in fonts have none), or None when the system has none."""
    roots = [Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Fonts", Path("/usr/share/fonts"), Path("/Library/Fonts")]
    names = ("msjhbd.ttc", "msjh.ttc", "mingliu.ttc", "kaiu.ttf", "simsun.ttc", "NotoSansCJK-Bold.ttc", "NotoSansCJK-Regular.ttc")
    for root in roots:
        for name in names:
            candidate = root / name
            if candidate.exists():
                return str(candidate)
    return None


class MeasureOverlay:
    """Owner of the actors of one renderer's measurement graphics."""

    def __init__(self, renderer: vtk.vtkRenderer) -> None:
        self._renderer = renderer
        self._actors: list = []
        self._labels: list[tuple[vtk.vtkTextActor, str, Color]] = []
        self._hover = self._text_actor("", (0.1, 0.1, 0.1))
        self._hover.GetActualPositionCoordinate().SetCoordinateSystemToDisplay()
        self._hover.GetPositionCoordinate().SetCoordinateSystemToDisplay()
        self._hover.SetVisibility(False)
        renderer.AddViewProp(self._hover)

    # -- actors -----------------------------------------------------------------------------------------------

    @staticmethod
    def _text_actor(text: str, frame: Color) -> vtk.vtkTextActor:
        actor = vtk.vtkTextActor()
        actor.SetInput(text)
        prop = actor.GetTextProperty()
        prop.SetFontSize(LABEL_FONT_PX)
        font = cjk_font_file()
        if font is not None:
            prop.SetFontFamily(VTK_FONT_FILE)
            prop.SetFontFile(font)
        else:
            prop.SetFontFamilyToArial()
        prop.BoldOn()
        prop.SetColor(0.05, 0.05, 0.25)
        prop.SetJustificationToCentered()
        prop.SetVerticalJustificationToCentered()
        prop.SetBackgroundColor(1.0, 1.0, 0.88)
        prop.SetBackgroundOpacity(0.92)
        prop.FrameOn()
        prop.SetFrameColor(*frame)
        prop.SetFrameWidth(2)
        actor.SetPickable(False)
        return actor

    def _geometry_actor(self, role: str, dashed: bool, lines: list, points: list) -> vtk.vtkActor2D:
        poly = vtk.vtkPolyData()
        vtk_points = vtk.vtkPoints()
        line_cells, vertex_cells = vtk.vtkCellArray(), vtk.vtkCellArray()
        for polyline in lines:
            first = vtk_points.GetNumberOfPoints()
            for p in polyline:
                vtk_points.InsertNextPoint(*p)
            line_cells.InsertNextCell(len(polyline))
            for k in range(len(polyline)):
                line_cells.InsertCellPoint(first + k)
        for p in points:
            index = vtk_points.InsertNextPoint(*p)
            vertex_cells.InsertNextCell(1)
            vertex_cells.InsertCellPoint(index)
        poly.SetPoints(vtk_points)
        poly.SetLines(line_cells)
        poly.SetVerts(vertex_cells)
        coordinate = vtk.vtkCoordinate()
        coordinate.SetCoordinateSystemToWorld()
        mapper = vtk.vtkPolyDataMapper2D()
        mapper.SetInputData(poly)
        mapper.SetTransformCoordinate(coordinate)
        mapper.ScalarVisibilityOff()
        actor = vtk.vtkActor2D()
        actor.SetMapper(mapper)
        prop = actor.GetProperty()
        prop.SetColor(*ROLE_COLORS.get(role, ROLE_COLORS["main"]))
        prop.SetLineWidth(1.5 if dashed else LINE_WIDTH)
        prop.SetPointSize(POINT_SIZE)
        if dashed:
            prop.SetLineStipplePattern(0xF0F0)
            prop.SetLineStippleRepeatFactor(2)
        actor.SetLayerNumber(0)
        actor.SetPickable(False)
        return actor

    # -- showing ----------------------------------------------------------------------------------------------

    def show(self, graphics, *, xyz: bool = True) -> None:  # type: ignore[no-untyped-def]
        """Replace what is drawn by ``graphics`` (the X / Y / Z legs only with ``xyz``)."""
        self._clear_items()
        shown = [g for g in graphics if xyz or g.role not in LEG_ROLES]
        groups: dict[tuple[str, bool], tuple[list, list]] = {}
        for g in shown:
            lines, points = groups.setdefault((g.role, g.dashed), ([], []))
            if g.kind == "point":
                points.extend(g.points)
            else:
                lines.append(g.points)
        for (role, dashed), (lines, points) in groups.items():
            actor = self._geometry_actor(role, dashed, lines, points)
            self._renderer.AddViewProp(actor)
            self._actors.append(actor)
        used: dict[tuple, int] = {}
        for g in shown:
            if not g.label:
                continue
            anchor = g.anchor
            key = tuple(round(v, 4) for v in anchor)
            used[key] = used.get(key, 0) + 1
            self._add_label(g, anchor, used[key] - 1)

    def _add_label(self, g: Graphic, anchor, stack: int) -> None:  # type: ignore[no-untyped-def]
        color = ROLE_COLORS.get(g.role, ROLE_COLORS["main"])
        actor = self._text_actor(g.label, color)
        reference = vtk.vtkCoordinate()
        reference.SetCoordinateSystemToWorld()
        reference.SetValue(*[float(v) for v in anchor])
        coordinate = actor.GetPositionCoordinate()
        coordinate.SetCoordinateSystemToDisplay()
        coordinate.SetReferenceCoordinate(reference)
        lines = g.label.count(chr(10)) + 1
        coordinate.SetValue(0.0, -stack * (lines * LABEL_FONT_PX * 1.35 + STACK_PX + 14))
        actor._reference = reference  # the coordinate does not own its reference
        actor.SetLayerNumber(1)
        self._renderer.AddViewProp(actor)
        self._labels.append((actor, g.label, color))

    def _clear_items(self) -> None:
        for actor in self._actors:
            self._renderer.RemoveViewProp(actor)
        for actor, _text, _color in self._labels:
            self._renderer.RemoveViewProp(actor)
        self._actors = []
        self._labels = []

    def clear(self) -> None:
        """Remove every line, label and the hover note."""
        self._clear_items()
        self._hover.SetVisibility(False)

    def remove(self) -> None:
        self.clear()
        self._renderer.RemoveViewProp(self._hover)

    # -- the small note next to the cursor -------------------------------------------------------------------------

    def set_hover(self, text: str, x: float, y_from_top: float, height: int) -> None:
        """Show ``text`` next to the cursor at pixel (x, y) (counted from the top of a ``height`` pixel high view)."""
        if not text:
            self._hover.SetVisibility(False)
            return
        self._hover.SetInput(text)
        self._hover.GetTextProperty().SetJustificationToLeft()
        self._hover.SetPosition(x + 16, max(4.0, height - y_from_top - 28))
        self._hover.SetVisibility(True)

    def hover_text(self) -> str:
        return self._hover.GetInput() if self._hover.GetVisibility() else ""

    # -- inspection (tests) -------------------------------------------------------------------------------------------

    def label_texts(self) -> list[str]:
        return [text for _actor, text, _color in self._labels]

    def label_actors(self) -> list:
        return [actor for actor, _text, _color in self._labels]

    def roles(self) -> set[str]:
        return {role for role in ROLE_COLORS if any(
            tuple(a.GetProperty().GetColor()) == ROLE_COLORS[role] for a in self._actors
        )}

    def actor_count(self) -> int:
        return len(self._actors)

    def label_display_positions(self) -> list[tuple[float, float]]:
        """Display position of every label (tests: labels must lie inside the view)."""
        out = []
        for actor in self.label_actors():
            x, y = actor.GetActualPositionCoordinate().GetComputedDisplayValue(self._renderer)
            out.append((float(x), float(y)))
        return out

