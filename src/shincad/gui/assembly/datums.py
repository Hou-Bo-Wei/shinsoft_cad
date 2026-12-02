"""Reference geometry of the components shown in the assembly view, and how it is picked.

Every component has its own 前／上／右基準面, its 原點 and the 基準面／基準軸 features of its part. They are
described once in the component's own coordinates (:class:`DatumItem`), drawn by
:class:`ComponentDatumDisplay` (moved with the component) and made pickable by the assembly pick scene,
so a mate can be made by clicking them, like in SolidWorks.

Pick keys: the assembly's own items use the bare name (``Pick("datum_plane", key="top")``,
``Pick("origin")``); a component's items are ``"<component id>:<name or feature id>"`` and, for the
origin, the component id.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cadquery
import numpy as np

from shincad.assembly.library import PartDatum
from shincad.gui import vtk_api as vtk
from shincad.gui.datum import ORIGIN_COLOR, PLANE_COLORS
from shincad.gui.reference_display import AXIS_COLOR, PLANE_BORDER, PLANE_FILL, _prop_actor
from shincad.gui.selection import Pick
from shincad.kernel import references as refs

__all__ = [
    "ComponentDatumDisplay",
    "DatumItem",
    "component_items",
    "component_of_pick",
    "datum_plane_pick",
    "feature_pick",
    "origin_pick",
    "split_key",
]

PLANE_LABELS = {"top": "上視基準面", "front": "前視基準面", "right": "右視基準面"}
MIN_HALF = 5.0
#: Visibility groups of the per-component items (the view menu switches them).
GROUPS = ("planes", "origin", "reference")


def datum_plane_pick(component_id: str | None, name: str) -> Pick:
    return Pick("datum_plane", key=name if component_id is None else f"{component_id}:{name}")


def origin_pick(component_id: str | None) -> Pick:
    return Pick("origin", key=component_id or "")


def feature_pick(kind: str, component_id: str, feature_id: str) -> Pick:
    return Pick(kind, key=f"{component_id}:{feature_id}")


def split_key(pick: Pick) -> tuple[str | None, str]:
    """(component id or None, name / feature id) of a datum pick."""
    if pick.kind == "origin":
        return (pick.key or None), ""
    if ":" in pick.key:
        component, _, rest = pick.key.partition(":")
        return component, rest
    return None, pick.key


def component_of_pick(pick: Pick) -> str | None:
    """The component a datum pick belongs to (``None``: the assembly itself or not a datum pick)."""
    if pick.kind in ("datum_plane", "origin", "ref_plane", "ref_axis"):
        return split_key(pick)[0]
    return None


@dataclass
class DatumItem:
    """One piece of reference geometry in the coordinates of its owner (a component, or the world)."""

    pick: Pick
    #: "plane" | "origin" | "axis"
    shape: str
    #: "planes" | "origin" | "reference"
    group: str
    corners: np.ndarray | None = None  # plane: (4, 3) loop order
    point: np.ndarray | None = None  # origin
    segment: np.ndarray | None = None  # axis: (2, 3)
    fill: tuple[float, float, float] = PLANE_FILL
    border: tuple[float, float, float] = PLANE_BORDER
    label: str = ""
    radius: float = 1.0  # origin marker

    def moved(self, pose: np.ndarray) -> "DatumItem":
        """The same item in world coordinates for a component at ``pose``."""
        rot, shift = pose[:3, :3], pose[:3, 3]
        return DatumItem(
            self.pick, self.shape, self.group,
            None if self.corners is None else self.corners @ rot.T + shift,
            None if self.point is None else rot @ self.point + shift,
            None if self.segment is None else self.segment @ rot.T + shift,
            self.fill, self.border, self.label, self.radius,
        )


@dataclass
class _Size:
    center: np.ndarray = field(default_factory=lambda: np.zeros(3))
    half: float = 20.0


def _size_of(shape: cadquery.Shape | None) -> _Size:
    if shape is None:
        return _Size()
    box = shape.BoundingBox()
    largest = max(box.xlen, box.ylen, box.zlen)
    return _Size(np.array([box.center.x, box.center.y, box.center.z]), max(MIN_HALF, 0.6 * largest))


def _plane_corners(origin: np.ndarray, x_dir: np.ndarray, y_dir: np.ndarray, center: np.ndarray, half: float) -> np.ndarray:
    normal = np.cross(x_dir, y_dir)
    foot = center - float((center - origin) @ normal) * normal
    return np.array([foot + sx * half * x_dir + sy * half * y_dir for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))])


def component_items(
    component_id: str, shape: cadquery.Shape | None, datums: tuple[PartDatum, ...] = ()
) -> list[DatumItem]:
    """Planes, origin and reference features of one component, in its own coordinates."""
    size = _size_of(shape)
    items: list[DatumItem] = []
    for name in ("top", "front", "right"):
        frame = refs.standard_plane_frame(name)
        corners = _plane_corners(np.array(frame.origin), np.array(frame.x_dir), np.array(frame.y_dir), size.center, size.half)
        fill, border = PLANE_COLORS[name]
        items.append(
            DatumItem(datum_plane_pick(component_id, name), "plane", "planes", corners=corners, fill=fill, border=border,
                      label=PLANE_LABELS[name])
        )
    items.append(
        DatumItem(origin_pick(component_id), "origin", "origin", point=np.zeros(3), label="原點",
                  radius=max(0.6, 0.03 * size.half))
    )
    for datum in datums:
        if datum.kind == "plane":
            x_dir, y_dir = np.array(datum.x_dir), np.array(datum.y_dir)
            corners = _plane_corners(np.array(datum.origin), x_dir, y_dir, size.center, size.half)
            items.append(
                DatumItem(feature_pick("ref_plane", component_id, datum.id), "plane", "reference", corners=corners,
                          label=datum.name)
            )
        else:
            direction = np.array(datum.x_dir)
            origin = np.array(datum.origin)
            mid = origin + float((size.center - origin) @ direction) * direction
            reach = 1.25 * size.half
            items.append(
                DatumItem(feature_pick("ref_axis", component_id, datum.id), "axis", "reference",
                          segment=np.array([mid - reach * direction, mid + reach * direction]), label=datum.name)
            )
    return items


def _poly_plane(corners: np.ndarray) -> tuple[vtk.vtkPolyData, vtk.vtkPolyData]:
    points = vtk.vtkPoints()
    for corner in corners:
        points.InsertNextPoint(*[float(c) for c in corner])
    fill_cells = vtk.vtkCellArray()
    fill_cells.InsertNextCell(4)
    for i in range(4):
        fill_cells.InsertCellPoint(i)
    fill = vtk.vtkPolyData()
    fill.SetPoints(points)
    fill.SetPolys(fill_cells)
    border_cells = vtk.vtkCellArray()
    for i in range(4):
        border_cells.InsertNextCell(2)
        border_cells.InsertCellPoint(i)
        border_cells.InsertCellPoint((i + 1) % 4)
    border = vtk.vtkPolyData()
    border.SetPoints(points)
    border.SetLines(border_cells)
    return fill, border


def _poly_segment(segment: np.ndarray) -> vtk.vtkPolyData:
    points = vtk.vtkPoints()
    for end in segment:
        points.InsertNextPoint(*[float(c) for c in end])
    cells = vtk.vtkCellArray()
    cells.InsertNextCell(2)
    cells.InsertCellPoint(0)
    cells.InsertCellPoint(1)
    poly = vtk.vtkPolyData()
    poly.SetPoints(points)
    poly.SetLines(cells)
    return poly


class ComponentDatumDisplay:
    """Draws the reference geometry of the components; hidden until a group is switched on."""

    def __init__(self, renderer: vtk.vtkRenderer) -> None:
        self._renderer = renderer
        self._visible = {group: False for group in GROUPS}
        #: component id -> (key of what was built, local items, actors by group)
        self._built: dict[str, tuple[object, list[DatumItem], dict[str, list[vtk.vtkActor]]]] = {}

    # -- content -----------------------------------------------------------------------------

    def sync(self, entries: dict[str, tuple[object, list[DatumItem]]]) -> None:
        """Show exactly the components in ``entries`` (``{id: (change key, local items)}``); unchanged ones are kept."""
        for cid in list(self._built):
            if cid not in entries or self._built[cid][0] != entries[cid][0]:
                self._remove(cid)
        for cid, (key, items) in entries.items():
            if cid in self._built:
                continue
            actors: dict[str, list[vtk.vtkActor]] = {group: [] for group in GROUPS}
            for item in items:
                for actor in self._actors_of(item):
                    actor.SetVisibility(self._visible[item.group])
                    self._renderer.AddActor(actor)
                    actors[item.group].append(actor)
            self._built[cid] = (key, items, actors)

    def _actors_of(self, item: DatumItem) -> list[vtk.vtkActor]:
        if item.shape == "plane":
            assert item.corners is not None
            fill, border = _poly_plane(item.corners)
            return [
                _prop_actor(fill, item.fill, opacity=0.10, offset=True),
                _prop_actor(border, item.border, opacity=0.8, width=1.2, offset=False),
            ]
        if item.shape == "axis":
            assert item.segment is not None
            return [_prop_actor(_poly_segment(item.segment), AXIS_COLOR, width=2.0, offset=False)]
        sphere = vtk.vtkSphereSource()
        sphere.SetThetaResolution(16)
        sphere.SetPhiResolution(12)
        sphere.SetRadius(item.radius)
        sphere.Update()
        actor = _prop_actor(sphere.GetOutput(), ORIGIN_COLOR, offset=True)
        actor.GetProperty().SetLighting(True)
        return [actor]

    def _remove(self, cid: str) -> None:
        _, _, actors = self._built.pop(cid)
        for group in actors.values():
            for actor in group:
                self._renderer.RemoveActor(actor)

    def set_poses(self, poses: dict[str, np.ndarray]) -> None:
        from shincad.gui.assembly.display import to_vtk_matrix

        for cid, (_, _, actors) in self._built.items():
            pose = poses.get(cid)
            if pose is None:
                continue
            matrix = to_vtk_matrix(pose)
            for group in actors.values():
                for actor in group:
                    actor.SetUserMatrix(matrix)

    # -- visibility ----------------------------------------------------------------------------

    def set_visible(self, group: str, visible: bool) -> None:
        if group not in GROUPS:
            raise ValueError(f"unknown datum group: {group!r}")
        self._visible[group] = bool(visible)
        for _, _, actors in self._built.values():
            for actor in actors[group]:
                actor.SetVisibility(bool(visible))

    def is_visible(self, group: str) -> bool:
        return self._visible[group]

    def actor_count(self, group: str | None = None) -> int:
        return sum(len(a) for _, _, actors in self._built.values() for g, a in actors.items() if group in (None, g))

    def clear(self) -> None:
        for cid in list(self._built):
            self._remove(cid)
