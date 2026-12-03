"""In-view result display shared by the 評估 tools (Wave BE).

SolidWorks draws the result of an evaluation tool in the graphics area: a marker with a leader line and a value tag,
the principal-axes triad of the mass properties, the red volume of an interference, the line of a clearance, the faulty
faces of a geometry check.  This module is the small toolbox for that:

* ``add_label``    a value tag (a Qt label) that follows a 3D anchor, joined to it by a leader line;
* ``add_points`` / ``add_segments`` / ``add_polyline`` / ``add_triad``  markers and lines that stay on top of the model;
* ``add_mesh``     a coloured, optionally translucent surface patch (an interference volume, a faulty face);
* ``add_legend``   a colour key in a corner of the view.

Everything belongs to an *owner* (a tool's name): ``clear(owner)`` removes exactly what that tool drew.  Items can be
given a *key*; ``emphasise(owner, key)`` shows one of them in the selection colour and ``frame(owner, key)`` zooms to
it, which is what choosing a row of a result list does.  One instance serves a viewport (``annotations_of``).

The label code is deliberately independent of the 量測 tool's (it is being rewritten on its own); the two can be merged
later.  Markers and lines live in a second renderer drawn over the first one, so a centre of mass inside a solid stays
visible.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt, QTimer
from PySide6.QtWidgets import QLabel, QWidget
from vtkmodules.util import numpy_support

from shincad.gui import vtk_api as vtk

RGB = tuple[float, float, float]
Vec3 = tuple[float, float, float]

#: What an emphasised item (the chosen row of a result list) is drawn in.
EMPHASIS_COLOR: RGB = (1.0, 0.82, 0.0)
GAP_PX = 3

__all__ = ["AnnotationLabel", "EMPHASIS_COLOR", "ViewAnnotations", "annotations_of", "css_color", "place_right"]


def place_right(widget: QWidget, anchor: QWidget, margin: int = 12, top: int = 48) -> None:
    """Move a result panel to the top-right corner of ``anchor`` (the graphics area), clear of the model in the middle."""
    try:
        widget.move(anchor.mapToGlobal(QPoint(max(anchor.width() - widget.width() - margin, 0), top)))
    except RuntimeError:
        pass


def css_color(color: RGB) -> str:
    return "#%02x%02x%02x" % tuple(int(round(max(0.0, min(1.0, c)) * 255)) for c in color)


class AnnotationLabel(QLabel):
    """A value tag in the view. Mouse events pass through to the graphics area underneath."""

    def __init__(self, text: str, parent: QWidget, color: RGB, anchor: Vec3, offset: tuple[int, int], key: object, leader: bool) -> None:
        super().__init__(text, parent)
        self.anchor = anchor
        self.offset = offset
        self.key = key
        self.leader = leader
        self.color = color
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)  # above the OpenGL view
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setObjectName("viewAnnotationLabel")
        self.set_emphasis(False)

    def set_emphasis(self, on: bool) -> None:
        border = css_color(EMPHASIS_COLOR if on else self.color)
        self.setStyleSheet(
            "#viewAnnotationLabel { background: rgba(255,255,255,235); color: #14213d; padding: 1px 6px;"
            f" border: {3 if on else 1}px solid {border}; font-weight: {'bold' if on else 'normal'}; }}"
        )
        self.adjustSize()


@dataclass
class _Item:
    key: object
    top: bool
    on: bool = False
    actors: list = field(default_factory=list)
    #: (actor, colour, line width, point size, opacity) as drawn normally; emphasis changes and restores these.
    styles: list = field(default_factory=list)
    labels: list = field(default_factory=list)
    bounds: tuple[float, float, float, float, float, float] | None = None


def _merge(a, b):  # type: ignore[no-untyped-def]
    if a is None:
        return b
    if b is None:
        return a
    return (min(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), max(a[3], b[3]), min(a[4], b[4]), max(a[5], b[5]))


def _bounds_of(points):  # type: ignore[no-untyped-def]
    p = np.asarray(points, dtype=float).reshape(-1, 3)
    if len(p) == 0:
        return None
    lo, hi = p.min(axis=0), p.max(axis=0)
    return (float(lo[0]), float(hi[0]), float(lo[1]), float(hi[1]), float(lo[2]), float(hi[2]))


def _points_of(points: np.ndarray) -> vtk.vtkPoints:
    vtk_points = vtk.vtkPoints()
    vtk_points.SetData(numpy_support.numpy_to_vtk(np.ascontiguousarray(points, dtype=np.float64), deep=True, array_type=vtk.VTK_DOUBLE))
    return vtk_points


def _poly_from_lines(points: np.ndarray, lines: list[list[int]], verts: bool) -> vtk.vtkPolyData:
    poly = vtk.vtkPolyData()
    poly.SetPoints(_points_of(points))
    cells = vtk.vtkCellArray()
    for line in lines:
        cells.InsertNextCell(len(line))
        for i in line:
            cells.InsertCellPoint(i)
    poly.SetLines(cells)
    if verts:
        vcells = vtk.vtkCellArray()
        for i in range(len(points)):
            vcells.InsertNextCell(1)
            vcells.InsertCellPoint(i)
        poly.SetVerts(vcells)
    return poly


def _prop_actor(poly: vtk.vtkPolyData, color: RGB, *, width: float = 1.0, size: float = 1.0, opacity: float = 1.0, lit: bool = False) -> vtk.vtkActor:
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputData(poly)
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    props = actor.GetProperty()
    props.SetColor(*color)
    props.SetOpacity(opacity)
    props.SetLighting(lit)
    props.SetLineWidth(width)
    props.SetPointSize(size)
    props.SetRenderPointsAsSpheres(True)
    actor.SetUseBounds(0)  # never changes how the model is framed
    actor.SetPickable(False)
    return actor


def _nudge(actor: vtk.vtkActor) -> None:
    """Draw in front of the surface the thing lies on."""
    mapper = actor.GetMapper()
    mapper.SetResolveCoincidentTopologyToPolygonOffset()
    mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-2.0, -2.0)
    mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-2.0, -66000.0)
    mapper.SetRelativeCoincidentTopologyPointOffsetParameter(-66000.0)


class ViewAnnotations(QObject):
    """The annotations of one viewport (obtain it with :func:`annotations_of`)."""

    def __init__(self, viewport) -> None:  # type: ignore[no-untyped-def]
        super().__init__(viewport)
        self.viewport = viewport
        self.renderer = viewport.scene.renderer
        self._items: dict[str, list[_Item]] = {}
        self._legends: dict[str, list[QLabel]] = {}
        self._top: vtk.vtkRenderer | None = None
        self._leader_actor: vtk.vtkActor2D | None = None
        self._leader_poly: vtk.vtkPolyData | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self.reposition)
        self.renderer.GetActiveCamera().AddObserver("ModifiedEvent", self._camera_changed)
        viewport.installEventFilter(self)

    # -- the overlay renderer -----------------------------------------------------------------------------

    def _overlay(self) -> vtk.vtkRenderer:
        """A second renderer in a layer above the model's: what it draws is never hidden by the model."""
        if self._top is None:
            window = self.viewport.input_widget.GetRenderWindow()
            top = vtk.vtkRenderer()
            top.SetLayer(1)
            top.InteractiveOff()
            top.SetActiveCamera(self.renderer.GetActiveCamera())
            top.SetBackgroundAlpha(0.0)
            top.SetAutomaticLightCreation(0)
            window.SetNumberOfLayers(max(2, window.GetNumberOfLayers()))
            window.AddRenderer(top)
            self._top = top
        return self._top

    # -- adding -------------------------------------------------------------------------------------------

    def _item(self, owner: str, key: object, top: bool) -> _Item:
        items = self._items.setdefault(owner, [])
        if key is not None:
            for item in items:
                if item.key == key and item.top == top:
                    return item
        item = _Item(key, top)
        items.append(item)
        return item

    def _install(self, item: _Item, actor: vtk.vtkActor, color: RGB, width: float, size: float, opacity: float) -> None:
        (self._overlay() if item.top else self.renderer).AddActor(actor)
        item.actors.append(actor)
        item.styles.append((actor, color, width, size, opacity))

    def add_points(self, owner: str, points, color: RGB, size: float = 12.0, *, key: object = None) -> vtk.vtkActor:
        pts = np.asarray(points, dtype=float).reshape(-1, 3)
        item = self._item(owner, key, True)
        item.bounds = _merge(item.bounds, _bounds_of(pts))
        actor = _prop_actor(_poly_from_lines(pts, [], True), color, size=size)
        self._install(item, actor, color, 1.0, size, 1.0)
        return actor

    def add_segments(self, owner: str, segments, color: RGB, width: float = 3.0, *, dots: bool = False, key: object = None) -> vtk.vtkActor:
        """Line segments given as consecutive point pairs (optionally with a dot at each end)."""
        pts = np.asarray(segments, dtype=float).reshape(-1, 3)
        item = self._item(owner, key, True)
        item.bounds = _merge(item.bounds, _bounds_of(pts))
        lines = [[2 * i, 2 * i + 1] for i in range(len(pts) // 2)]
        size = width * 3.0
        actor = _prop_actor(_poly_from_lines(pts, lines, dots), color, width=width, size=size)
        self._install(item, actor, color, width, size, 1.0)
        return actor

    def add_polyline(self, owner: str, points, color: RGB, width: float = 3.0, *, key: object = None, on_top: bool = False) -> vtk.vtkActor:
        pts = np.asarray(points, dtype=float).reshape(-1, 3)
        item = self._item(owner, key, on_top)
        item.bounds = _merge(item.bounds, _bounds_of(pts))
        actor = _prop_actor(_poly_from_lines(pts, [list(range(len(pts)))], False), color, width=width)
        if not on_top:
            _nudge(actor)
        self._install(item, actor, color, width, 1.0, 1.0)
        return actor

    def add_mesh(
        self, owner: str, vertices, triangles, color: RGB, opacity: float = 0.7, *, key: object = None, outline: bool = True
    ) -> vtk.vtkActor | None:
        """A coloured surface patch lying in the model's scene (so it is hidden by what is in front of it)."""
        v = np.asarray(vertices, dtype=float).reshape(-1, 3)
        t = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
        if len(v) == 0 or len(t) == 0:
            return None
        item = self._item(owner, key, False)
        item.bounds = _merge(item.bounds, _bounds_of(v))
        poly = vtk.vtkPolyData()
        poly.SetPoints(_points_of(v))
        cells = vtk.vtkCellArray()
        conn = np.empty((len(t), 4), dtype=np.int64)
        conn[:, 0] = 3
        conn[:, 1:] = t
        cells.ImportLegacyFormat(numpy_support.numpy_to_vtkIdTypeArray(conn.ravel(), deep=True))
        poly.SetPolys(cells)
        normals = vtk.vtkPolyDataNormals()
        normals.SetInputData(poly)
        normals.SplittingOff()
        normals.Update()
        smooth = vtk.vtkPolyData()
        smooth.DeepCopy(normals.GetOutput())
        actor = _prop_actor(smooth, color, opacity=opacity, lit=True)
        props = actor.GetProperty()
        props.SetAmbient(0.45)
        props.SetDiffuse(0.6)
        mapper = actor.GetMapper()
        mapper.SetResolveCoincidentTopologyToPolygonOffset()
        mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-3.0, -3.0)
        self._install(item, actor, color, 1.0, 1.0, opacity)
        if outline:
            edges = vtk.vtkFeatureEdges()
            edges.SetInputData(smooth)
            edges.BoundaryEdgesOn()
            edges.FeatureEdgesOn()
            edges.SetFeatureAngle(35.0)
            edges.NonManifoldEdgesOff()
            edges.Update()
            edge_poly = vtk.vtkPolyData()
            edge_poly.DeepCopy(edges.GetOutput())
            dark = (color[0] * 0.55, color[1] * 0.55, color[2] * 0.55)
            edge_actor = _prop_actor(edge_poly, dark, width=1.6)
            _nudge(edge_actor)
            self._install(item, edge_actor, dark, 1.6, 1.0, 1.0)
        return actor

    def add_triad(
        self, owner: str, origin: Vec3, axes, length: float,
        colors: tuple[RGB, RGB, RGB] = ((0.9, 0.1, 0.1), (0.1, 0.65, 0.1), (0.15, 0.3, 0.95)), *, key: object = None,
    ) -> list[Vec3]:
        """Three arrows from ``origin`` along the rows of ``axes`` (3 x 3); returns the three tips."""
        o = np.asarray(origin, dtype=float)
        tips: list[Vec3] = []
        for row, color in zip(np.asarray(axes, dtype=float).reshape(3, 3), colors):
            norm = float(np.linalg.norm(row))
            d = row / norm if norm > 0.0 else np.array([1.0, 0.0, 0.0])
            tip = o + d * length
            tips.append((float(tip[0]), float(tip[1]), float(tip[2])))
            self.add_segments(owner, [o, o + d * length * 0.86], color, width=4.0, key=key)
            self._add_cone(owner, o + d * length * 0.86, d, length * 0.14, length * 0.05, color, key)
        return tips

    def _add_cone(self, owner: str, base: np.ndarray, direction: np.ndarray, height: float, radius: float, color: RGB, key: object) -> None:
        helper = np.array([1.0, 0.0, 0.0]) if abs(direction[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        u = np.cross(direction, helper)
        u /= np.linalg.norm(u)
        w = np.cross(direction, u)
        steps = 14
        ring = [base + radius * (math.cos(2 * math.pi * i / steps) * u + math.sin(2 * math.pi * i / steps) * w) for i in range(steps)]
        pts = np.array([*ring, base + direction * height, base])
        apex, centre = steps, steps + 1
        poly = vtk.vtkPolyData()
        poly.SetPoints(_points_of(pts))
        cells = vtk.vtkCellArray()
        for i in range(steps):
            j = (i + 1) % steps
            for tri in ((i, j, apex), (j, i, centre)):
                cells.InsertNextCell(3)
                for p in tri:
                    cells.InsertCellPoint(p)
        poly.SetPolys(cells)
        item = self._item(owner, key, True)
        self._install(item, _prop_actor(poly, color), color, 1.0, 1.0, 1.0)

    def add_label(
        self, owner: str, text: str, anchor: Vec3, color: RGB = (0.85, 0.2, 0.2), *, offset: tuple[int, int] = (26, -30),
        key: object = None, tooltip: str = "", leader: bool = True,
    ) -> AnnotationLabel:
        """A value tag near the screen position of ``anchor``, joined to it by a leader line."""
        label = AnnotationLabel(text, self.viewport, color, (float(anchor[0]), float(anchor[1]), float(anchor[2])), offset, key, leader)
        if tooltip:
            label.setToolTip(tooltip)
        item = self._item(owner, key, True)
        item.labels.append(label)
        item.bounds = _merge(item.bounds, _bounds_of(np.array([anchor], dtype=float)))
        self.reposition(render=False)
        label.show()
        label.raise_()
        self.viewport.render()
        return label

    def add_legend(self, owner: str, title: str, entries: list[tuple[str, RGB]], corner: str = "top-right") -> QLabel:
        """A colour key (swatch + text per entry) in a corner of the view."""
        rows = "".join(
            f"<tr><td><span style='background-color:{css_color(c)};'>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;</span></td><td>&nbsp;{t}</td></tr>"
            for t, c in entries
        )
        label = QLabel(f"<b>{title}</b><table>{rows}</table>", self.viewport)
        label.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        label.setObjectName("viewAnnotationLegend")
        label.setProperty("corner", corner)
        label.setStyleSheet("#viewAnnotationLegend { background: rgba(255,255,255,235); color: #14213d; padding: 4px 8px; border: 1px solid #8795a8; }")
        label.adjustSize()
        self._legends.setdefault(owner, []).append(label)
        self.reposition(render=False)
        label.show()
        label.raise_()
        return label

    # -- looking at it -------------------------------------------------------------------------------------

    def has(self, owner: str) -> bool:
        return bool(self._items.get(owner) or self._legends.get(owner))

    def labels(self, owner: str, key: object = None) -> list[AnnotationLabel]:
        return [lab for item in self._items.get(owner, []) for lab in item.labels if key is None or item.key == key]

    def texts(self, owner: str) -> list[str]:
        return [lab.text() for lab in self.labels(owner)]

    def legends(self, owner: str) -> list[QLabel]:
        return list(self._legends.get(owner, []))

    def actors(self, owner: str, key: object = None) -> list:
        return [a for item in self._items.get(owner, []) for a in item.actors if key is None or item.key == key]

    def keys(self, owner: str) -> list:
        seen: list = []
        for item in self._items.get(owner, []):
            if item.key is not None and item.key not in seen:
                seen.append(item.key)
        return seen

    def emphasised(self, owner: str) -> list:
        found: list = []
        for item in self._items.get(owner, []):
            if item.on and item.key not in found:
                found.append(item.key)
        return found

    def bounds(self, owner: str, key: object = None):  # type: ignore[no-untyped-def]
        result = None
        for item in self._items.get(owner, []):
            if key is None or item.key == key:
                result = _merge(result, item.bounds)
        return result

    def emphasise(self, owner: str, key: object = None) -> None:
        """Draw the items of ``key`` in the selection colour and the others normally (``None``: all normal)."""
        for item in self._items.get(owner, []):
            on = key is not None and item.key == key
            item.on = on
            for actor, color, width, size, opacity in item.styles:
                props = actor.GetProperty()
                props.SetColor(*(EMPHASIS_COLOR if on else color))
                props.SetLineWidth(width + (2.0 if on else 0.0))
                props.SetPointSize(size + (3.0 if on else 0.0))
                props.SetOpacity(max(opacity, 0.9) if on else opacity)
            for label in item.labels:
                label.set_emphasis(on)
        self.reposition(render=False)
        self.viewport.render()

    def frame(self, owner: str, key: object = None, *, margin: float = 0.6) -> bool:
        """Bring the items of ``key`` into view (the view direction stays, the camera moves and zooms)."""
        box = self.bounds(owner, key)
        if box is None:
            return False
        model = self.viewport.scene.model_bounds()
        diag = math.dist((model[0], model[2], model[4]), (model[1], model[3], model[5])) if model is not None else 100.0
        pad = max(max(box[1] - box[0], box[3] - box[2], box[5] - box[4]) * margin, diag * 0.08, 1e-3)
        grown = (box[0] - pad, box[1] + pad, box[2] - pad, box[3] + pad, box[4] - pad, box[5] + pad)

        def apply() -> None:
            self.renderer.ResetCamera(*grown)
            self.viewport.scene.refresh_clipping_range()
            self.viewport.camera_held = True

        self.viewport.change_view(apply)
        return True

    # -- removing -------------------------------------------------------------------------------------------

    def clear(self, owner: str | None = None) -> None:
        """Remove everything ``owner`` drew (all owners when ``None``)."""
        names = [owner] if owner is not None else list(self._items.keys() | self._legends.keys())
        for name in names:
            for item in self._items.pop(name, []):
                for actor in item.actors:
                    (self._top if item.top and self._top is not None else self.renderer).RemoveActor(actor)
                for label in item.labels:
                    label.hide()
                    label.setParent(None)
                    label.deleteLater()
            for legend in self._legends.pop(name, []):
                legend.hide()
                legend.setParent(None)
                legend.deleteLater()
        self.reposition(render=False)
        self.viewport.render()

    # -- keeping the tags where they belong -------------------------------------------------------------------

    def _camera_changed(self, *_args) -> None:  # type: ignore[no-untyped-def]
        if any(item.labels for items in self._items.values() for item in items):
            self.reposition(render=False)  # before the render this change triggers, so the leader lines are in step

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # type: ignore[override]
        if obj is self.viewport and event.type() == QEvent.Type.Resize and (self._items or self._legends):
            self._timer.start()
        return False

    def reposition(self, render: bool = True) -> None:
        """Put every tag next to its anchor (tags that would overlap are moved apart) and redraw the leader lines."""
        widget = self.viewport.input_widget
        ratio = widget.devicePixelRatioF()
        height, width = widget.height(), widget.width()
        tags = [label for items in self._items.values() for item in items for label in item.labels]
        placed: list[QRect] = []
        points: list[tuple[float, float]] = []
        for label in sorted(tags, key=lambda lab: lab.offset[1]):
            self.renderer.SetWorldPoint(*label.anchor, 1.0)
            self.renderer.WorldToDisplay()
            dx, dy, dz = self.renderer.GetDisplayPoint()
            ax, ay = dx / ratio, height - dy / ratio
            visible = -1.0 <= dz <= 1.0 and -50 <= ax <= width + 50 and -50 <= ay <= height + 50
            label.setVisible(visible)
            if not visible:
                continue
            x = int(ax + label.offset[0] - (label.width() if label.offset[0] < 0 else 0))
            y = int(ay + label.offset[1] - label.height() / 2)
            x = max(2, min(x, width - label.width() - 2))
            y = max(2, min(y, height - label.height() - 2))
            rect = QRect(x, y, label.width(), label.height())
            for other in placed:
                if rect.intersects(other):
                    rect.moveTop(other.bottom() + GAP_PX)
            rect.moveTop(min(rect.top(), max(2, height - rect.height() - 2)))
            placed.append(rect)
            label.move(rect.topLeft())
            if label.leader:
                near = QPoint(min(max(int(ax), rect.left()), rect.right()), min(max(int(ay), rect.top()), rect.bottom()))
                points.append((ax * ratio, (height - ay) * ratio))
                points.append((near.x() * ratio, (height - near.y()) * ratio))
        for legends in self._legends.values():
            for legend in legends:
                legend.adjustSize()
                corner = str(legend.property("corner") or "top-right")
                x = width - legend.width() - 10 if corner.endswith("right") else 10
                y = 52 if corner.startswith("top") else height - legend.height() - 10
                legend.move(x, y)
        self._set_leaders(points)
        for lab in [*tags, *(lg for lgs in self._legends.values() for lg in lgs)]:
            lab.raise_()
        if render:
            self.viewport.render()

    def _set_leaders(self, points: list[tuple[float, float]]) -> None:
        if not points:
            if self._leader_actor is not None:
                self._leader_actor.SetVisibility(False)
            return
        if self._leader_actor is None:
            self._leader_poly = vtk.vtkPolyData()
            mapper = vtk.vtkPolyDataMapper2D()
            mapper.SetInputData(self._leader_poly)
            actor = vtk.vtkActor2D()
            actor.SetMapper(mapper)
            actor.GetProperty().SetColor(0.08, 0.13, 0.24)
            actor.GetProperty().SetLineWidth(1.4)
            self._overlay().AddViewProp(actor)
            self._leader_actor = actor
        poly = self._leader_poly
        assert poly is not None
        vtk_points = vtk.vtkPoints()
        cells = vtk.vtkCellArray()
        for i in range(0, len(points), 2):
            first = vtk_points.GetNumberOfPoints()
            vtk_points.InsertNextPoint(points[i][0], points[i][1], 0.0)
            vtk_points.InsertNextPoint(points[i + 1][0], points[i + 1][1], 0.0)
            cells.InsertNextCell(2)
            cells.InsertCellPoint(first)
            cells.InsertCellPoint(first + 1)
        poly.SetPoints(vtk_points)
        poly.SetLines(cells)
        poly.Modified()
        self._leader_actor.SetVisibility(True)

    @property
    def leader_count(self) -> int:
        """How many leader lines are drawn now (for tests)."""
        if self._leader_actor is None or not self._leader_actor.GetVisibility() or self._leader_poly is None:
            return 0
        return self._leader_poly.GetNumberOfLines()


def annotations_of(viewport) -> ViewAnnotations:  # type: ignore[no-untyped-def]
    """The (single) :class:`ViewAnnotations` of ``viewport``."""
    existing = getattr(viewport, "_view_annotations", None)
    if existing is None:
        existing = ViewAnnotations(viewport)
        viewport._view_annotations = existing
    return existing
