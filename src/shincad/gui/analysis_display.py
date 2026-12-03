"""Colour displays of the 評估 analyses: face classes, scalar fields with a legend, and 斑馬紋.

While one is shown the model's shaded surfaces are hidden and one overlay actor (the same tessellation, coloured)
stands in for them; the black edges stay. ``clear`` gives the normal shading back.
"""

from __future__ import annotations

import math

import numpy as np
from vtkmodules.util import numpy_support

from shincad.gui import vtk_api as vtk
from shincad.kernel.analysis import FaceField, zebra_coordinates
from shincad.kernel.mesh import FaceMesh

RGB = tuple[float, float, float]

DRAFT_COLORS: dict[str, RGB] = {
    "positive": (0.25, 0.75, 0.35),
    "negative": (0.85, 0.22, 0.20),
    "requires": (0.98, 0.82, 0.20),
    "straddle": (0.30, 0.50, 0.90),
}
UNDERCUT_COLORS: dict[str, RGB] = {
    "direction1": (0.25, 0.65, 0.90),
    "direction2": (0.25, 0.75, 0.35),
    "parallel": (0.80, 0.80, 0.80),
    "undercut": (0.95, 0.45, 0.10),
}
NO_DATA_COLOR = (0.62, 0.62, 0.64)
ZEBRA_PERIODS = 128


def _lut(colors: list[RGB], nan: RGB = NO_DATA_COLOR) -> vtk.vtkLookupTable:
    lut = vtk.vtkLookupTable()
    lut.SetNumberOfTableValues(len(colors))
    for i, (r, g, b) in enumerate(colors):
        lut.SetTableValue(i, r, g, b, 1.0)
    lut.SetNanColor(*nan, 1.0)
    return lut


def thickness_colors(target: float, vmax: float, steps: int = 256) -> list[RGB]:
    """Colour table over [0, vmax]: red → yellow below the ``target`` thickness, green → blue above it."""
    colors: list[RGB] = []
    for i in range(steps):
        value = vmax * i / (steps - 1)
        if value < target:
            f = value / target if target > 0 else 1.0
            colors.append((1.0, 0.85 * f * f, 0.0))  # red at 0 thickness, orange-yellow near the target
        else:
            f = (value - target) / (vmax - target) if vmax > target else 0.0
            colors.append((0.2 * (1 - f), 0.8 - 0.4 * f, 0.3 + 0.7 * f))
    return colors


def curvature_colors(steps: int = 256) -> list[RGB]:
    """Blue (concave) → light grey (flat) → red (convex) over [-m, m]."""
    grey, blue, red = np.array((0.85, 0.85, 0.85)), np.array((0.10, 0.30, 0.85)), np.array((0.85, 0.12, 0.12))
    colors: list[RGB] = []
    for i in range(steps):
        f = 2.0 * i / (steps - 1) - 1.0
        end = blue if f < 0 else red
        c = grey + (end - grey) * abs(f)
        colors.append((float(c[0]), float(c[1]), float(c[2])))
    return colors


def curvature_range(fields: list[FaceField]) -> float:
    """Symmetric colour range of a curvature display: the 95th percentile of |value| (so one sharp spot does not flatten it)."""
    values = np.concatenate([f.values for f in fields]) if fields else np.zeros(0)
    values = np.abs(values[np.isfinite(values)])
    if len(values) == 0 or float(values.max()) < 1e-12:
        return 1.0
    top = float(np.percentile(values, 95))
    return top if top > 1e-12 else float(values.max())


def _parts_to_poly(parts: list[tuple[np.ndarray, np.ndarray, np.ndarray]]):  # type: ignore[no-untyped-def]
    """One vtkPolyData from (vertices, normals, triangles) of each face; also the vertex count per part."""
    vertices, normals, triangles, counts = [], [], [], []
    offset = 0
    for v, n, t in parts:
        if len(v) == 0 or len(t) == 0:
            counts.append(0)
            continue
        vertices.append(v)
        normals.append(n)
        triangles.append(t + offset)
        offset += len(v)
        counts.append(len(v))
    poly = vtk.vtkPolyData()
    if not vertices:
        return poly, counts
    all_v = np.concatenate(vertices)
    all_t = np.concatenate(triangles)
    points = vtk.vtkPoints()
    points.SetData(numpy_support.numpy_to_vtk(np.ascontiguousarray(all_v), deep=True, array_type=vtk.VTK_DOUBLE))
    cells = vtk.vtkCellArray()
    conn = np.empty((len(all_t), 4), dtype=np.int64)
    conn[:, 0] = 3
    conn[:, 1:] = all_t
    cells.ImportLegacyFormat(numpy_support.numpy_to_vtkIdTypeArray(conn.ravel(), deep=True))
    poly.SetPoints(points)
    poly.SetPolys(cells)
    poly.GetPointData().SetNormals(numpy_support.numpy_to_vtk(np.ascontiguousarray(np.concatenate(normals), dtype=np.float32), deep=True))
    return poly, counts


class AnalysisDisplay:
    """The overlay actor and legend of one viewport's colour display."""

    def __init__(self, viewport) -> None:  # type: ignore[no-untyped-def]
        self.viewport = viewport
        self.scene = viewport.scene
        self.actor: vtk.vtkActor | None = None
        self.bar: vtk.vtkScalarBarActor | None = None
        self.kind: str | None = None
        self._camera_tag: int | None = None
        self._zebra_normals: np.ndarray | None = None
        self._zebra_tcoords = None
        self._zebra_poly = None
        self.zebra_stripes = 12.0
        self.zebra_vertical = True

    @property
    def active(self) -> bool:
        return self.actor is not None

    # -- common --------------------------------------------------------------------------------------

    def _install(self, actor: vtk.vtkActor, kind: str) -> None:
        self.clear(render=False)
        self.actor = actor
        self.kind = kind
        actor.SetPickable(False)
        self.scene.renderer.AddActor(actor)
        self.scene.overlay_actors.append(actor)
        self.scene.set_surfaces_hidden(True)
        self._notify()

    def _notify(self) -> None:
        """Clipping of a running section view has to reach the new actor."""
        section = getattr(self.viewport, "section_view", None)
        if section is not None and section.active:
            section.refresh()

    def clear(self, *, render: bool = True) -> None:
        """Remove the colour display and show the normal shading again."""
        if self._camera_tag is not None:
            self.scene.renderer.GetActiveCamera().RemoveObserver(self._camera_tag)
            self._camera_tag = None
        if self.actor is not None:
            self.scene.renderer.RemoveActor(self.actor)
            if self.actor in self.scene.overlay_actors:
                self.scene.overlay_actors.remove(self.actor)
            self.actor = None
        if self.bar is not None:
            self.scene.renderer.RemoveViewProp(self.bar)
            self.bar = None
        self.kind = None
        self._zebra_normals = None
        self.scene.set_surfaces_hidden(False)
        if render:
            self.viewport.render()

    def _make_actor(self, poly, mapper_setup=None) -> vtk.vtkActor:  # type: ignore[no-untyped-def]
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(poly)
        mapper.SetResolveCoincidentTopologyToPolygonOffset()
        if mapper_setup is not None:
            mapper_setup(mapper)
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        props = actor.GetProperty()
        props.SetSpecular(0.25)
        props.SetSpecularPower(30)
        return actor

    # -- face classes (拔模分析, 底切分析) ------------------------------------------------------------

    def show_classes(
        self, meshes: list[FaceMesh], classes: list[str | None], palette: dict[str, RGB], kind: str
    ) -> None:
        poly, counts = _parts_to_poly([(m.vertices, m.normals, m.triangles) for m in meshes])
        colors = np.zeros((poly.GetNumberOfPoints(), 3), dtype=np.uint8)
        cursor = 0
        for count, name in zip(counts, classes):
            rgb = palette.get(name, NO_DATA_COLOR) if name is not None else NO_DATA_COLOR
            colors[cursor : cursor + count] = [int(round(c * 255)) for c in rgb]
            cursor += count
        array = numpy_support.numpy_to_vtk(colors, deep=True, array_type=vtk.VTK_UNSIGNED_CHAR)
        array.SetName("colors")
        poly.GetPointData().SetScalars(array)

        def setup(mapper) -> None:  # type: ignore[no-untyped-def]
            mapper.SetColorModeToDirectScalars()
            mapper.ScalarVisibilityOn()

        self._install(self._make_actor(poly, setup), kind)
        self.viewport.render()

    # -- scalar fields (曲率, 厚度分析) ---------------------------------------------------------------

    def show_field(
        self, fields: list[FaceField], colors: list[RGB], value_range: tuple[float, float], title: str, kind: str
    ) -> None:
        poly, counts = _parts_to_poly([(f.vertices, f.normals, f.triangles) for f in fields])
        values = np.concatenate([f.values for f, c in zip(fields, counts) if c]) if poly.GetNumberOfPoints() else np.zeros(0)
        scalars = numpy_support.numpy_to_vtk(np.ascontiguousarray(values, dtype=np.float64), deep=True, array_type=vtk.VTK_DOUBLE)
        scalars.SetName("value")
        poly.GetPointData().SetScalars(scalars)
        lut = _lut(colors)
        lut.SetRange(*value_range)

        def setup(mapper) -> None:  # type: ignore[no-untyped-def]
            mapper.SetLookupTable(lut)
            mapper.SetScalarRange(*value_range)
            mapper.SetColorModeToMapScalars()
            mapper.ScalarVisibilityOn()
            mapper.InterpolateScalarsBeforeMappingOn()

        self._install(self._make_actor(poly, setup), kind)
        bar = vtk.vtkScalarBarActor()
        bar.SetLookupTable(lut)
        bar.SetTitle(title)
        bar.SetNumberOfLabels(5)
        bar.SetOrientationToVertical()
        bar.SetWidth(0.07)
        bar.SetHeight(0.55)
        bar.SetPosition(0.86, 0.22)
        bar.SetLabelFormat("%.3g")
        bar.UnconstrainedFontSizeOn()
        for text in (bar.GetTitleTextProperty(), bar.GetLabelTextProperty()):
            text.SetColor(1.0, 1.0, 1.0)
            text.SetFontSize(15)
            text.ShadowOn()
        self.scene.renderer.AddViewProp(bar)
        self.bar = bar
        self.viewport.render()

    # -- 斑馬紋 ---------------------------------------------------------------------------------------

    def show_zebra(self, meshes: list[FaceMesh], stripes: float = 12.0, vertical: bool = True) -> None:
        self.zebra_stripes, self.zebra_vertical = float(stripes), bool(vertical)
        poly, counts = _parts_to_poly([(m.vertices, m.normals, m.triangles) for m in meshes])
        normals = np.concatenate([m.normals for m, c in zip(meshes, counts) if c]) if counts and any(counts) else np.zeros((0, 3))
        tcoords = vtk.vtkFloatArray()
        tcoords.SetNumberOfComponents(2)
        tcoords.SetNumberOfTuples(len(normals))
        poly.GetPointData().SetTCoords(tcoords)
        image = vtk.vtkImageData()
        image.SetDimensions(ZEBRA_PERIODS, 1, 1)
        image.AllocateScalars(vtk.VTK_UNSIGNED_CHAR, 3)
        pixels = numpy_support.vtk_to_numpy(image.GetPointData().GetScalars()).reshape(ZEBRA_PERIODS, 3)
        x = (np.arange(ZEBRA_PERIODS) + 0.5) / ZEBRA_PERIODS
        wave = np.clip((np.sin(2.0 * math.pi * x) * 6.0), -1.0, 1.0) * 0.5 + 0.5  # soft-edged black and white
        pixels[:] = (wave[:, None] * 245 + 10).astype(np.uint8)
        texture = vtk.vtkTexture()
        texture.SetInputData(image)
        texture.RepeatOn()
        texture.InterpolateOn()

        def setup(mapper) -> None:  # type: ignore[no-untyped-def]
            mapper.ScalarVisibilityOff()

        actor = self._make_actor(poly, setup)
        actor.SetTexture(texture)
        actor.GetProperty().SetLighting(False)
        self._install(actor, "zebra")
        self._zebra_normals, self._zebra_tcoords, self._zebra_poly = normals, tcoords, poly
        camera = self.scene.renderer.GetActiveCamera()
        self._camera_tag = camera.AddObserver("ModifiedEvent", lambda *_: self.update_zebra())
        self.update_zebra()
        self.viewport.render()

    def update_zebra(self) -> None:
        """Recompute the stripe coordinates for the present view direction (the stripes move with the view)."""
        if self._zebra_normals is None or self._zebra_tcoords is None or len(self._zebra_normals) == 0:
            return
        camera = self.scene.renderer.GetActiveCamera()
        direction = np.array(camera.GetDirectionOfProjection())
        up = np.array(camera.GetViewUp())
        right = np.cross(direction, up)
        axis = right if self.zebra_vertical else up
        s = zebra_coordinates(self._zebra_normals, tuple(direction), tuple(axis), self.zebra_stripes)  # type: ignore[arg-type]
        tc = np.column_stack([s, np.full(len(s), 0.5)]).astype(np.float32)
        flat = numpy_support.numpy_to_vtk(tc, deep=True)
        self._zebra_tcoords.DeepCopy(flat)
        self._zebra_tcoords.Modified()
        if self._zebra_poly is not None:
            self._zebra_poly.Modified()

    def zebra_values(self) -> np.ndarray:
        """The stripe coordinates now set on the vertices (for tests)."""
        if self._zebra_tcoords is None:
            return np.zeros(0)
        return numpy_support.vtk_to_numpy(self._zebra_tcoords)[:, 0].copy()
