"""What the 靜態應力分析 draws in the viewport: tinted fixture / load faces with force arrows, the result plot, the max / min markers.

The result plot itself is the same overlay the 評估 colour analyses use (``AnalysisDisplay.show_field``): the model's
shading is hidden and one coloured copy of the tessellation, optionally moved by the displacement, stands in for it.
"""

from __future__ import annotations

import math

import numpy as np
from vtkmodules.util import numpy_support

from shincad.gui import vtk_api as vtk
from shincad.gui.analysis_display import AnalysisDisplay
from shincad.kernel.mesh import FaceMesh
from shincad.simulation.setup import StudyConfig, face_samples, resolve_faces
from shincad.kernel.analysis import FaceField
from shincad.simulation.study import FOS_CAP, StudyResult, resolve_direction
from shincad.simulation.units import ResultUnits

__all__ = ["PLOTS", "SimulationDisplay", "fos_colors", "rainbow_colors"]

RGB = tuple[float, float, float]
FIXTURE_COLOR: RGB = (0.18, 0.70, 0.30)
LOAD_COLOR: RGB = (0.90, 0.25, 0.20)
#: plot key -> (scalar bar title, field kind of ``StudyResult``, deformed). The bar and marker text is drawn by VTK's
#: own font, which has no Chinese glyphs, so it is plain ASCII.
PLOTS = {
    "vm": ("von Mises ({stress})", "vm", False),
    "disp": ("Displacement ({length})", "disp", False),
    "fos": ("Factor of safety", "fos", False),
    "deformed": ("Deformed, von Mises ({stress})", "vm", True),
    "mode": ("Mode shape (relative)", "disp", True),
}
_ARROW_SIDES = 8


def rainbow_colors(steps: int = 256) -> list[RGB]:
    """Blue → cyan → green → yellow → red."""
    stops = [(0.0, (0.10, 0.20, 0.85)), (0.25, (0.10, 0.75, 0.95)), (0.5, (0.20, 0.80, 0.30)), (0.75, (0.98, 0.90, 0.15)), (1.0, (0.90, 0.12, 0.10))]
    out: list[RGB] = []
    for i in range(steps):
        t = i / (steps - 1)
        for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
            if t <= t1:
                f = (t - t0) / (t1 - t0)
                out.append(tuple(c0[k] + f * (c1[k] - c0[k]) for k in range(3)))  # type: ignore[arg-type]
                break
    return out


def fos_colors(vmax: float, steps: int = 256) -> list[RGB]:
    """Red below a factor of safety of 1, then yellow → green → blue up to ``vmax``."""
    out: list[RGB] = []
    for i in range(steps):
        v = vmax * i / (steps - 1)
        if v < 1.0:
            out.append((0.88, 0.10, 0.10))
            continue
        f = min((v - 1.0) / max(vmax - 1.0, 1e-9), 1.0)
        if f < 0.5:
            g = f / 0.5
            out.append((1.0 - 0.8 * g, 0.85 - 0.10 * g, 0.0 + 0.30 * g))
        else:
            g = (f - 0.5) / 0.5
            out.append((0.20, 0.75 - 0.35 * g, 0.30 + 0.60 * g))
    return out


def _poly(vertices: np.ndarray, triangles: np.ndarray):  # type: ignore[no-untyped-def]
    poly = vtk.vtkPolyData()
    points = vtk.vtkPoints()
    points.SetData(numpy_support.numpy_to_vtk(np.ascontiguousarray(vertices, dtype=np.float64), deep=True, array_type=vtk.VTK_DOUBLE))
    cells = vtk.vtkCellArray()
    conn = np.empty((len(triangles), 4), dtype=np.int64)
    conn[:, 0] = 3
    conn[:, 1:] = triangles
    cells.ImportLegacyFormat(numpy_support.numpy_to_vtkIdTypeArray(conn.ravel(), deep=True))
    poly.SetPoints(points)
    poly.SetPolys(cells)
    return poly


def arrow_mesh(tail: np.ndarray, tip: np.ndarray, radius: float) -> tuple[np.ndarray, np.ndarray]:
    """Triangles of an arrow from ``tail`` to ``tip``: a prism shaft and a cone head."""
    axis = tip - tail
    length = float(np.linalg.norm(axis))
    d = axis / max(length, 1e-12)
    helper = np.array([1.0, 0.0, 0.0]) if abs(d[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    u = np.cross(d, helper)
    u /= np.linalg.norm(u)
    v = np.cross(d, u)
    ang = np.linspace(0.0, 2.0 * math.pi, _ARROW_SIDES, endpoint=False)
    ring = np.cos(ang)[:, None] * u + np.sin(ang)[:, None] * v
    head = min(length * 0.4, radius * 5.0)
    neck = tip - d * head
    vertices = np.vstack([tail + ring * radius, neck + ring * radius, neck + ring * radius * 2.4, [tip], [tail]])
    n = _ARROW_SIDES
    a, b, c, apex, base = np.arange(n), np.arange(n, 2 * n), np.arange(2 * n, 3 * n), 3 * n, 3 * n + 1
    tris = []
    for i in range(n):
        j = (i + 1) % n
        tris += [(a[i], a[j], b[j]), (a[i], b[j], b[i]), (b[i], b[j], c[j]), (b[i], c[j], c[i]), (c[i], c[j], apex), (a[j], a[i], base)]
    return vertices, np.array(tris)


class SimulationDisplay:
    """Owns the setup markers, the result overlay's legend and the max / min markers of one viewport."""

    def __init__(self, viewport, analysis_display: AnalysisDisplay) -> None:  # type: ignore[no-untyped-def]
        self.viewport = viewport
        self.scene = viewport.scene
        self.plot = analysis_display
        self._setup: list = []
        self._markers: list = []
        self._probes: list = []
        self.units = ResultUnits()
        self.plot_key: str | None = None

    # -- setup: tinted faces and arrows ----------------------------------------------------------------

    def clear_setup(self, *, render: bool = True) -> None:
        for actor in self._setup:
            self.scene.renderer.RemoveActor(actor)
        self._setup = []
        if render:
            self.viewport.render()

    def _tint(self, meshes: list[FaceMesh], faces: list[int], color: RGB, lift: float) -> None:
        vertices, triangles, offset = [], [], 0
        for index in faces:
            m = meshes[index]
            if len(m.triangles) == 0:
                continue
            vertices.append(m.vertices + m.normals * lift)
            triangles.append(m.triangles + offset)
            offset += len(m.vertices)
        if not vertices:
            return
        actor = self._actor(_poly(np.concatenate(vertices), np.concatenate(triangles)), color, 0.55)
        self._setup.append(actor)

    def _actor(self, poly, color: RGB, opacity: float = 1.0):  # type: ignore[no-untyped-def]
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(poly)
        mapper.ScalarVisibilityOff()
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        actor.GetProperty().SetColor(*color)
        actor.GetProperty().SetOpacity(opacity)
        if opacity < 1.0:
            actor.GetProperty().LightingOff()
        actor.SetPickable(False)
        self.scene.renderer.AddActor(actor)
        return actor

    def show_setup(self, shape, meshes: list[FaceMesh], config: StudyConfig, diagonal: float) -> None:  # type: ignore[no-untyped-def]
        """Tint the fixed faces green and the loaded faces red, with arrows for the loads."""
        self.clear_setup(render=False)
        lift = 0.0015 * diagonal
        for fixture in config.fixtures:
            try:
                self._tint(meshes, resolve_faces(shape, fixture.faces), FIXTURE_COLOR, lift)
            except ValueError:
                continue
        for load in config.loads:
            try:
                faces = resolve_faces(shape, load.faces)
                self._tint(meshes, faces, LOAD_COLOR, lift * 1.5)
                self._arrows(shape, meshes, faces, load, diagonal)
            except ValueError:
                continue
        self.viewport.render()

    def _arrows(self, shape, meshes, faces, load, diagonal: float) -> None:  # type: ignore[no-untyped-def]
        samples = face_samples(meshes, faces, diagonal / 8.0)
        count = min(len(samples.points), 12)
        pick = np.unique(np.linspace(0, len(samples.points) - 1, count).astype(int))
        direction = resolve_direction(shape, load.direction)
        length, radius = 0.16 * diagonal, 0.011 * diagonal
        vertices, triangles, offset = [], [], 0
        for i in pick:
            point, normal = samples.points[i], samples.normals[i]
            if direction is None:
                d = normal if load.reverse else -normal
            else:
                d = -direction if load.reverse else direction
            into = float(d @ normal) < -0.2
            tail, tip = (point - d * length, point) if into else (point, point + d * length)
            v, t = arrow_mesh(tail, tip, radius)
            vertices.append(v)
            triangles.append(t + offset)
            offset += len(v)
        self._setup.append(self._actor(_poly(np.concatenate(vertices), np.concatenate(triangles)), LOAD_COLOR))

    # -- results -----------------------------------------------------------------------------------------

    def show_plot(self, result: StudyResult, key: str, deformation_scale: float, markers: bool = True, units: ResultUnits | None = None) -> None:
        units = units or ResultUnits()
        title, kind, deformed = PLOTS[key]
        title = title.format(stress=units.stress_label, length=units.length_label)
        factor = {"vm": units.stress_factor, "disp": 1.0 / units.length_factor, "fos": 1.0}[kind] if key != "mode" else 1.0
        scale = deformation_scale if deformed or key == "disp" else 0.0
        if key == "deformed":
            scale = deformation_scale
        fields = [FaceField(f.index, f.vertices, f.normals, f.triangles, f.values * factor) for f in result.face_fields(kind, scale)]
        high = result.extremes(kind)[0] * factor
        if kind == "fos":
            fos_min = result.extremes("fos")[2]
            top = min(max(3.0, 5.0 * fos_min), FOS_CAP) if np.isfinite(fos_min) else 3.0
            colors, value_range = fos_colors(top), (0.0, top)
        else:
            top = high if np.isfinite(high) and high > 0 else 1.0
            colors, value_range = rainbow_colors(), (0.0, top)
        self.plot.show_field(fields, colors, value_range, title, "simulation")
        self.plot_key = key
        self.units = units
        self.clear_markers(render=False)
        if markers:
            self._show_markers(result, kind, scale, units)
        self.viewport.render()

    def clear_plot(self, *, render: bool = True) -> None:
        self.clear_markers(render=False)
        if self.plot.kind == "simulation":
            self.plot.clear(render=False)
        self.plot_key = None
        if render:
            self.viewport.render()

    def clear_markers(self, *, render: bool = True) -> None:
        for actor in self._markers:
            self.scene.renderer.RemoveViewProp(actor)
        self._markers = []
        self.clear_probe(render=False)
        if render:
            self.viewport.render()

    def _label(self, where: np.ndarray, text: str, color: RGB):  # type: ignore[no-untyped-def]
        """A text anchored at a world point and drawn in the overlay pass, so the model never hides it."""
        actor = vtk.vtkTextActor()
        actor.SetInput(text)
        coordinate = actor.GetPositionCoordinate()
        coordinate.SetCoordinateSystemToWorld()
        coordinate.SetValue(*[float(v) for v in where])
        prop = actor.GetTextProperty()
        prop.SetFontSize(16)
        prop.SetColor(*color)
        prop.BoldOn()
        prop.SetVerticalJustificationToCentered()
        prop.SetBackgroundColor(1.0, 1.0, 1.0)
        prop.SetBackgroundOpacity(0.78)
        prop.FrameOn()
        prop.SetFrameColor(*color)
        actor.SetPickable(False)
        self.scene.renderer.AddViewProp(actor)
        return actor

    def _show_markers(self, result: StudyResult, kind: str, deformation_scale: float, units: ResultUnits) -> None:
        hi, hi_at, lo, lo_at = result.extremes(kind)
        factor, unit = {
            "vm": (units.stress_factor, " " + units.stress_label), "disp": (1.0 / units.length_factor, " " + units.length_label), "fos": (1.0, ""),
        }[kind]
        for value, at, color, label in ((hi, hi_at, (0.85, 0.1, 0.1), "Max"), (lo, lo_at, (0.1, 0.2, 0.85), "Min")):
            if not np.isfinite(value):
                continue
            where = np.asarray(at, dtype=float)
            if deformation_scale:
                where = where + deformation_scale * result.displacement_at(where[None, :])[0]
            self._markers.append(self._label(where, f"+ {label} {value * factor:.4g}{unit}", color))

    # -- the probe (探測) --------------------------------------------------------------------------------

    def show_probe(self, result: StudyResult, point: np.ndarray, kind: str, deformation_scale: float, units: ResultUnits) -> str:
        """Label the value of field ``kind`` at ``point`` (a point on the undeformed model) and return the text."""
        values = result.values_at(point)
        text_by_kind = {
            "vm": f"{values['vm'] * units.stress_factor:.4g} {units.stress_label}",
            "disp": f"{values['disp'] / units.length_factor:.4g} {units.length_label}",
            "fos": f"{values['fos']:.3g}",
        }
        text = text_by_kind[kind]
        where = np.asarray(point, dtype=float)
        if deformation_scale:
            where = where + deformation_scale * result.displacement_at(where[None, :])[0]
        self._probes.append(self._label(where, f"+ {text}", (0.1, 0.1, 0.1)))
        self.viewport.render()
        return text

    def clear_probe(self, *, render: bool = True) -> None:
        for actor in self._probes:
            self.scene.renderer.RemoveViewProp(actor)
        self._probes = []
        if render:
            self.viewport.render()

    def set_text_scale(self, factor: float) -> None:
        """Scale the legend and marker text (for pictures rendered larger than the window)."""
        bar = self.plot.bar
        if bar is not None:
            for text in (bar.GetTitleTextProperty(), bar.GetLabelTextProperty()):
                text.SetFontSize(int(round(15 * factor)))
        for marker in self._markers:
            marker.GetTextProperty().SetFontSize(int(round(16 * factor)))

    def plot_props(self) -> tuple[list, list]:
        """(actors, other props) that make up the plot now, for an offscreen picture of it."""
        actors = [self.plot.actor] if self.plot.actor is not None else []
        props = [p for p in (self.plot.bar, *self._markers) if p is not None]
        return actors, props

    def clear_all(self) -> None:
        self.clear_setup(render=False)
        self.clear_plot(render=False)
        self.viewport.render()
