"""The 量測 tool of the part and assembly windows (SolidWorks' Measure).

While it is open every click in the view adds or removes an item (no Ctrl needed) and a click on empty space clears;
the result is drawn in the view (``MeasureOverlay``) and listed in the floating ``MeasurePanel``. ``MeasureTool`` is
the same for both windows; a ``MeasureHost`` turns what a window has picked into measurable items.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

import cadquery
import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal

from shincad.gui.analysis_measure import MeasurePanel
from shincad.gui.analysis_panels import place_near
from shincad.gui.measure_format import measure_format
from shincad.gui.measure_overlay import MeasureOverlay
from shincad.gui.pick_scene import Geometry, View
from shincad.gui.selection import Pick
from shincad.kernel.analysis_measure import PlaneItem, plane_of
from shincad.kernel.errors import KernelError
from shincad.kernel.measure_result import MeasureResult, brief_text, measure_items

_logger = logging.getLogger("shincad.gui")

#: Picks the tool can measure.
MEASURABLE = ("face", "edge", "vertex", "origin", "datum_plane", "ref_plane", "ref_axis")
PLANE_NAMES = {"top": "上視基準面", "front": "前視基準面", "right": "右視基準面"}
HISTORY_LIMIT = 50
#: Milliseconds the camera must rest before a screen projection is measured again.
CAMERA_SETTLE_MS = 120


@dataclass
class Entry:
    """One measured item: the pick it came from (None for a clicked point), its geometry and its name in the list."""

    pick: Pick | None
    item: object
    name: str


def datum_item(pick: Pick, geometry: Geometry) -> object | None:
    """The measurable item of an origin, a datum plane or a reference axis from the geometry it is drawn with."""
    if pick.kind == "origin":
        return cadquery.Vertex.makeVertex(*[float(v) for v in geometry.points[0]]) if geometry.points is not None and len(geometry.points) else None
    if pick.kind in ("datum_plane", "ref_plane"):
        if geometry.triangles is None or not len(geometry.triangles):
            return None
        a, b, c = geometry.triangles[0]
        normal = np.cross(b - a, c - a)
        return PlaneItem(tuple(float(v) for v in a), tuple(float(v) for v in normal)) if np.linalg.norm(normal) > 1e-12 else None
    if pick.kind == "ref_axis":
        if not geometry.lines:
            return None
        line = np.asarray(geometry.lines[0], dtype=float)
        if np.linalg.norm(line[-1] - line[0]) < 1e-9:
            return None
        return cadquery.Edge.makeLine(cadquery.Vector(*line[0]), cadquery.Vector(*line[-1]))
    return None


def nearest_on_polyline(view: View, polyline: np.ndarray, cursor: np.ndarray) -> np.ndarray | None:
    """The point of a 3D polyline that is nearest to the display position ``cursor`` (None for a degenerate line)."""
    poly = np.asarray(polyline, dtype=float).reshape(-1, 3)
    if len(poly) < 2:
        return None
    xy, depth = view.project(poly)
    a, b = xy[:-1], xy[1:]
    ab = b - a
    length2 = np.maximum(np.einsum("ij,ij->i", ab, ab), 1e-12)
    t = np.clip(np.einsum("ij,ij->i", cursor - a, ab) / length2, 0.0, 1.0)
    dist = np.linalg.norm(a + ab * t[:, None] - cursor, axis=1)
    dist[(depth[:-1] <= 1e-6) | (depth[1:] <= 1e-6)] = np.inf
    i = int(np.argmin(dist))
    if not np.isfinite(dist[i]):
        return None
    return poly[i] + (poly[i + 1] - poly[i]) * t[i]


# -- hosts ----------------------------------------------------------------------------------------------------------------


class MeasureHost:
    """What the tool needs from a window: its picks as measurable items, units, and the claim on mouse clicks."""

    def __init__(self, window) -> None:  # type: ignore[no-untyped-def]
        self.window = window
        self.selection = window.selection
        self.picker = window.picker
        self.viewport = window.viewport
        self.controller = window.controller

    # -- to override --------------------------------------------------------------------------------------------------

    def units(self):  # type: ignore[no-untyped-def]
        from shincad.gui.units_ui import units_of_controller

        return units_of_controller(self.controller)

    def resolve(self, pick: Pick) -> Entry | None:
        raise NotImplementedError

    def geometry_of(self, pick: Pick) -> Geometry:
        raise NotImplementedError

    def face_point(self, view: View, x: float, y: float) -> tuple[float, float, float] | None:
        raise NotImplementedError

    def claims_click(self, x: float, y_top: float, pick: Pick | None, delegate: Callable[[float, float], None]) -> bool:
        """True when another tool of the window owns this click (it was handled; the measure tool does nothing)."""
        return False

    def add_escape(self, handler: Callable[[], bool]) -> None:
        raise NotImplementedError

    def remove_escape(self, handler: Callable[[], bool]) -> None:
        raise NotImplementedError

    def invalidate(self) -> None:
        """The document changed: forget cached shapes."""

    # -- shared ---------------------------------------------------------------------------------------------------------

    def entries(self) -> list[Entry]:
        found = []
        for pick in self.selection.items():
            if pick.kind in MEASURABLE:
                entry = self.resolve(pick)
                if entry is not None:
                    found.append(entry)
        return found

    def pick_at(self, x: float, y_top: float) -> Pick | None:
        try:
            return self.picker.pick_at(x, y_top)
        except Exception:  # noqa: BLE001  (picking must never break the tool)
            _logger.exception("picking failed")
            return None

    def snap_point(self, x: float, y_top: float) -> tuple[float, float, float] | None:
        """The world point a click at (x, y) means in point-to-point mode: a vertex, a point on an edge or a point on a face."""
        view = View(self.viewport.scene.renderer)
        y = view.height - 1 - y_top
        pick = self.pick_at(x, y_top)
        if pick is not None and pick.kind in ("vertex", "origin"):
            entry = self.resolve(pick)
            if entry is not None and isinstance(entry.item, cadquery.Vertex):
                return (entry.item.X, entry.item.Y, entry.item.Z)
        if pick is not None and pick.kind == "edge":
            lines = self.geometry_of(pick).lines
            if lines:
                near = nearest_on_polyline(view, lines[0], np.array([x, y], dtype=float))
                if near is not None:
                    return (float(near[0]), float(near[1]), float(near[2]))
        return self.face_point(view, x, y)


class PartMeasureHost(MeasureHost):
    """The part window: picks index the faces, edges and vertices of the displayed shape."""

    def __init__(self, window) -> None:  # type: ignore[no-untyped-def]
        super().__init__(window)
        self._pools: tuple[object, dict[str, list]] | None = None

    def invalidate(self) -> None:
        self._pools = None

    def _pool(self, kind: str) -> list:
        shape = self.controller.display_shape
        if shape is None:
            return []
        if self._pools is None or self._pools[0] is not shape:
            self._pools = (shape, {"face": shape.Faces(), "edge": shape.Edges(), "vertex": shape.Vertices()})
        return self._pools[1][kind]

    def _feature_name(self, key: str) -> str:
        part = self.controller.part
        try:
            return part.find(key).name if part is not None else key
        except KeyError:
            return key

    def resolve(self, pick: Pick) -> Entry | None:
        if pick.kind in ("face", "edge", "vertex"):
            pool = self._pool(pick.kind)
            if not 0 <= pick.index < len(pool):
                return None
            label = {"face": "面", "edge": "邊", "vertex": "頂點"}[pick.kind]
            return Entry(pick, pool[pick.index], f"{label}<{pick.index + 1}>")
        if pick.kind == "origin":
            return Entry(pick, cadquery.Vertex.makeVertex(0, 0, 0), "原點")
        item = datum_item(pick, self.geometry_of(pick))
        if item is None:
            return None
        name = PLANE_NAMES.get(pick.key) if pick.kind == "datum_plane" else self._feature_name(pick.key)
        return Entry(pick, item, name or pick.key)

    def geometry_of(self, pick: Pick) -> Geometry:
        return self.picker.scene.geometry(pick)

    def face_point(self, view: View, x: float, y: float):  # type: ignore[no-untyped-def]
        hit = self.picker.scene.face_point(view, x, y)
        return None if hit is None else hit[1]

    def claims_click(self, x, y_top, pick, delegate) -> bool:  # type: ignore[no-untyped-def]
        picker = self.picker
        if picker.point_placer is not None or picker.plane_mode:
            delegate(x, y_top)
            return True
        return pick is not None and any(hook(pick, False) for hook in list(picker.click_hooks))

    def add_escape(self, handler) -> None:  # type: ignore[no-untyped-def]
        self.picker.escape_hooks.append(handler)

    def remove_escape(self, handler) -> None:  # type: ignore[no-untyped-def]
        if handler in self.picker.escape_hooks:
            self.picker.escape_hooks.remove(handler)


class AssemblyMeasureHost(MeasureHost):
    """The assembly window: picks are faces, edges and vertices of the components in their shown poses, and datum items."""

    def __init__(self, window) -> None:  # type: ignore[no-untyped-def]
        super().__init__(window)
        self._shapes: dict | None = None
        self._world: dict[str, tuple[bytes, dict[str, list]]] = {}

    def invalidate(self) -> None:
        self._shapes = None
        self._world = {}

    def _shape_of(self, component_id: str):  # type: ignore[no-untyped-def]
        if self._shapes is None:
            from shincad.assembly import lightweight
            from shincad.assembly.problem import component_shapes

            controller = self.controller
            self._shapes, _ = component_shapes(
                controller.assembly, only=lightweight.shapes_needed(controller.document, controller.assembly)
            )
        return self._shapes.get(component_id)

    def _pools(self, component_id: str) -> dict[str, list] | None:
        from shincad.assembly.problem import world_shape

        pose = self.window._datum_poses().get(component_id)  # includes the parts inside rigid subassemblies
        shape = self._shape_of(component_id)
        if shape is None or pose is None:
            return None
        stamp = np.asarray(pose, dtype=float).tobytes()
        cached = self._world.get(component_id)
        if cached is None or cached[0] != stamp:
            moved = world_shape(shape, pose)
            cached = (stamp, {"face": moved.Faces(), "edge": moved.Edges(), "vertex": moved.Vertices()})
            self._world[component_id] = cached
        return cached[1]

    def _component_name(self, component_id: str) -> str:
        from shincad.assembly import nested

        try:
            return nested.component_record(self.controller.assembly, component_id).name
        except KeyError:
            return component_id

    def resolve(self, pick: Pick) -> Entry | None:
        if pick.kind in ("face", "edge", "vertex"):
            pools = self._pools(pick.key)
            if pools is None or not 0 <= pick.index < len(pools[pick.kind]):
                return None
            label = {"face": "面", "edge": "邊", "vertex": "頂點"}[pick.kind]
            return Entry(pick, pools[pick.kind][pick.index], f"{self._component_name(pick.key)}@{label}<{pick.index + 1}>")
        if pick.kind in ("origin", "datum_plane", "ref_plane", "ref_axis"):
            item = datum_item(pick, self.geometry_of(pick))
            if item is None:
                return None
            from shincad.gui.assembly.datums import PLANE_LABELS, split_key

            component, name = split_key(pick)
            what = "原點" if pick.kind == "origin" else PLANE_LABELS.get(name, name)
            return Entry(pick, item, what if component is None else f"{self._component_name(component)}@{what}")
        return None

    def geometry_of(self, pick: Pick) -> Geometry:
        return self.picker.scene.geometry_of(pick)

    def face_point(self, view: View, x: float, y: float):  # type: ignore[no-untyped-def]
        hit = self.picker.scene.face_point_of(view, x, y)
        return None if hit is None else hit[1]

    def claims_click(self, x, y_top, pick, delegate) -> bool:  # type: ignore[no-untyped-def]
        picker = self.picker
        if picker.additive:  # a form is collecting components
            delegate(x, y_top)
            return True
        return picker.click_override is not None and bool(picker.click_override(x, y_top))

    def add_escape(self, handler) -> None:  # type: ignore[no-untyped-def]
        self.picker.on_escape.append(handler)

    def remove_escape(self, handler) -> None:  # type: ignore[no-untyped-def]
        if handler in self.picker.on_escape:
            self.picker.on_escape.remove(handler)


# -- the tool ---------------------------------------------------------------------------------------------------------------


class MeasureTool(QObject):
    """State and behaviour of the open 量測 tool of one window."""

    #: The result was recomputed (what is shown changed).
    refreshed = Signal()

    def __init__(self, window, host: MeasureHost) -> None:  # type: ignore[no-untyped-def]
        super().__init__(window)
        self.window = window
        self.host = host
        self.panel: MeasurePanel | None = None
        self.overlay: MeasureOverlay | None = None
        self.active = False
        self.condition = "min"
        self.decimals = 3
        self.unit: str | None = None
        self.xyz = False
        self.point_mode = False
        self.projection = "none"
        self.projection_plane: tuple[np.ndarray, np.ndarray] | None = None
        self.projection_name = ""
        self.awaiting_plane = False
        self.points: list[tuple[float, float, float]] = []
        self.result: MeasureResult | None = None
        self.history: list[tuple[str, str]] = []
        self._last: tuple[tuple, str, str] | None = None  # (key, one line, full text) of the measurement on screen
        self._saved_click = None
        self._saved_hover = None
        self._camera_tag: int | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(CAMERA_SETTLE_MS)
        self._timer.timeout.connect(self._camera_settled)
        self._hover_shown = False

    # -- opening and closing ---------------------------------------------------------------------------------------

    def start(self) -> None:
        """Open the tool (the items already selected are measured at once)."""
        if self.active:
            self.panel.show()  # type: ignore[union-attr]
            self.panel.raise_()  # type: ignore[union-attr]
            self.refresh()
            return
        host = self.host
        self.active = True
        if self.panel is None:
            self.panel = MeasurePanel(self.window)
            self._connect_panel(self.panel)
            place_near(self.panel, host.viewport)
        self._sync_panel_choices()
        self.overlay = MeasureOverlay(host.viewport.scene.renderer)
        style = host.viewport.interaction_style
        self._saved_click, self._saved_hover = style.on_left_click, style.on_hover
        self._own_click, self._own_hover = self._on_click, self._on_hover
        style.on_left_click, style.on_hover = self._own_click, self._own_hover
        host.add_escape(self._on_escape)
        host.selection.changed.connect(self._selection_changed)
        host.controller.changed.connect(self._document_changed)
        host.controller.replaced.connect(self.stop)
        self._camera_tag = host.viewport.scene.renderer.GetActiveCamera().AddObserver("ModifiedEvent", self._camera_changed)
        self._last = None
        self.panel.show()
        self.refresh()

    def stop(self) -> None:
        """Close the tool: the graphics go away and the clicks are the window's again."""
        if not self.active:
            return
        self._remember_last()
        self.active = False
        host = self.host
        style = host.viewport.interaction_style
        if style.on_left_click == self._own_click:
            style.on_left_click = self._saved_click
        if style.on_hover == self._own_hover:
            style.on_hover = self._saved_hover
        host.remove_escape(self._on_escape)
        for signal, slot in (
            (host.selection.changed, self._selection_changed),
            (host.controller.changed, self._document_changed),
            (host.controller.replaced, self.stop),
        ):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        if self._camera_tag is not None:
            host.viewport.scene.renderer.GetActiveCamera().RemoveObserver(self._camera_tag)
            self._camera_tag = None
        self._timer.stop()
        if self.overlay is not None:
            self.overlay.remove()
            self.overlay = None
        if self.panel is not None:
            self.panel.hide()
        self.points = []
        self.awaiting_plane = False
        self.result = None
        host.viewport.render()

    def toggle(self) -> None:
        self.stop() if self.active else self.start()

    # -- the panel -------------------------------------------------------------------------------------------------------

    def _connect_panel(self, panel: MeasurePanel) -> None:
        panel.settings_changed.connect(self._settings_changed)
        panel.point_mode_changed.connect(self.set_point_mode)
        panel.projection_changed.connect(self.set_projection)
        panel.remove_requested.connect(self.remove_row)
        panel.clear_requested.connect(self.clear)
        panel.closed.connect(self.stop)

    def _sync_panel_choices(self) -> None:
        panel = self.panel
        assert panel is not None
        for widget in (panel.condition_box, panel.unit_box, panel.decimals_spin, panel.xyz_check):
            widget.blockSignals(True)
        panel.set_condition(self.condition)
        panel.unit_box.setCurrentIndex(max(0, panel.unit_box.findData(self.unit)))
        panel.decimals_spin.setValue(self.decimals)
        panel.xyz_check.setChecked(self.xyz)
        for widget in (panel.condition_box, panel.unit_box, panel.decimals_spin, panel.xyz_check):
            widget.blockSignals(False)
        panel.set_point_mode(self.point_mode)
        panel.set_projection(self.projection, self.projection_name)
        panel.set_history(self.history)

    def _settings_changed(self) -> None:
        panel = self.panel
        assert panel is not None
        self.condition, self.unit, self.decimals, self.xyz = panel.condition(), panel.unit(), panel.decimals(), panel.show_xyz()
        self.refresh()

    # -- choices ---------------------------------------------------------------------------------------------------------

    def set_point_mode(self, on: bool) -> None:
        if on == self.point_mode:
            return
        self._remember_last()
        self.point_mode = on
        self.points = []
        self.awaiting_plane = False
        if self.panel is not None:
            self.panel.set_point_mode(on)
        self.refresh()

    def set_projection(self, key: str) -> None:
        """投影於: ``none``, ``screen`` (the plane facing the camera) or ``face`` (the next planar face / plane clicked)."""
        if key == "face":
            self.awaiting_plane = True
            self.projection_plane = None
            self.projection_name = ""
            self.projection = "none"
            if self.panel is not None:
                self.panel.set_projection("face", None)
            self.window.statusBar().showMessage("投影於：請在圖形區點選要投影的平面或基準面", 8000)
        else:
            self.awaiting_plane = False
            self.projection = key
            self.projection_plane = None
            self.projection_name = ""
            if self.panel is not None:
                self.panel.set_projection(key)
        self.refresh()

    def _projection(self) -> tuple | None:
        if self.projection == "screen":
            camera = self.host.viewport.scene.renderer.GetActiveCamera()
            direction = np.array(camera.GetFocalPoint()) - np.array(camera.GetPosition())
            return tuple(camera.GetFocalPoint()), tuple(direction / np.linalg.norm(direction))
        if self.projection == "face" and self.projection_plane is not None:
            return tuple(self.projection_plane[0]), tuple(self.projection_plane[1])
        return None

    def clear(self) -> None:
        """清除: nothing is measured any more."""
        self.points = []
        self.host.selection.clear()
        self.refresh()

    def remove_row(self, row: int) -> None:
        if self.point_mode:
            if 0 <= row < len(self.points):
                del self.points[row]
            self.refresh()
            return
        entries = self.host.entries()
        if 0 <= row < len(entries) and entries[row].pick is not None:
            self.host.selection.toggle(entries[row].pick)

    # -- measuring -------------------------------------------------------------------------------------------------------

    def entries(self) -> list[Entry]:
        if self.point_mode:
            return [Entry(None, p, f"點 {i + 1}") for i, p in enumerate(self.points)]
        return self.host.entries()

    def format(self):  # type: ignore[no-untyped-def]
        return measure_format(self.host.units(), self.unit, self.decimals)

    def measure(self) -> MeasureResult | None:
        """Measure what is picked now with the panel's choices (None when nothing is picked or it cannot be measured)."""
        entries = self.entries()
        if not entries:
            return None
        return measure_items([e.item for e in entries], self.condition, self.format(), self._projection())

    def refresh(self) -> None:
        """Measure again and update the list, the text and the graphics."""
        if not self.active or self.panel is None or self.overlay is None:
            return
        entries = self.entries()
        key = self._key(entries)
        self._note_history(key)
        message = ""
        result = None
        try:
            if entries:
                result = measure_items([e.item for e in entries], self.condition, self.format(), self._projection())
        except KernelError as exc:
            message = str(exc)
        except Exception as exc:  # noqa: BLE001  (a measurement must never break the window)
            _logger.exception("measure failed")
            message = f"無法量測：{exc}"
        self.result = result
        self.panel.set_items([e.name for e in entries])
        if result is not None:
            self.panel.set_text(result.text())
            self.overlay.show(result.graphics, xyz=self.xyz)
            self.window.statusBar().showMessage("量測：" + result.headline(), 8000)
            names = " ↔ ".join(e.name for e in entries[:2]) + (f" 等 {len(entries)} 項" if len(entries) > 2 else "")
            self._last = (tuple(key), f"{names}：{result.headline()}", result.text())
        else:
            self.panel.set_text(message or ("請在模型上依序點兩個點。" if self.point_mode else "尚未選取任何項目。"))
            self.overlay.show([], xyz=self.xyz)
            if message:
                self.window.statusBar().showMessage(message, 6000)
            self._last = None
        self.host.viewport.render()
        self.refreshed.emit()

    @staticmethod
    def _key(entries: list[Entry]) -> list:
        return [e.pick if e.pick is not None else tuple(round(float(v), 6) for v in e.item) for e in entries]

    # -- history ---------------------------------------------------------------------------------------------------------

    def _note_history(self, new_key: list) -> None:
        """A measurement is finished when the next selection no longer extends it: it goes to the history."""
        if self._last is None:
            return
        previous = list(self._last[0])
        if new_key[: len(previous)] != previous:
            self._remember_last()

    def _remember_last(self) -> None:
        if self._last is None:
            return
        entry = (self._last[1], self._last[2])
        if not self.history or self.history[-1] != entry:
            self.history.append(entry)
            del self.history[:-HISTORY_LIMIT]
            if self.panel is not None:
                self.panel.set_history(self.history)
        self._last = None

    # -- events ----------------------------------------------------------------------------------------------------------

    def _selection_changed(self) -> None:
        if not self.point_mode:
            self.refresh()

    def _document_changed(self) -> None:
        self.host.invalidate()
        self.refresh()

    def _camera_changed(self, *_args) -> None:  # type: ignore[no-untyped-def]
        if self.active and self.projection == "screen":
            self._timer.start()

    def _camera_settled(self) -> None:
        if self.active and self.projection == "screen":
            self.refresh()

    def _on_escape(self) -> bool:
        """Esc cancels a started step first: the projection plane being asked for, the clicked points."""
        if not self.active:
            return False
        if self.awaiting_plane:
            self.awaiting_plane = False
            self.set_projection("none")
            return True
        if self.point_mode and self.points:
            self.points = []
            self.refresh()
            return True
        return False

    def _on_hover(self, x: float, y_top: float) -> None:
        if self._saved_hover is not None:
            self._saved_hover(x, y_top)
        self._update_hover(x, y_top)

    def _update_hover(self, x: float, y_top: float) -> None:
        """With nothing picked the item under the cursor shows its length / area / position in a small note."""
        overlay = self.overlay
        if overlay is None:
            return
        text = ""
        if not self.point_mode and not self.awaiting_plane and not self.host.selection.items():
            pick = self.host.picker.hover_target
            entry = self.host.resolve(pick) if pick is not None and pick.kind in MEASURABLE else None
            if entry is not None:
                text = brief_text(entry.item, self.format())
        if text or self._hover_shown:
            overlay.set_hover(text, x, y_top, self.host.viewport.scene.renderer.GetSize()[1])
            self._hover_shown = bool(text)
            self.host.viewport.render()

    def _on_click(self, x: float, y_top: float) -> None:
        saved = self._saved_click
        host = self.host
        if not self.active or not host.picker.enabled:
            if saved is not None:
                saved(x, y_top)
            return
        pick = None if self.point_mode else host.pick_at(x, y_top)
        if host.claims_click(x, y_top, pick, saved or (lambda _x, _y: None)):
            return
        if self.point_mode:
            self._click_point(x, y_top)
            return
        if self.awaiting_plane:
            self._choose_plane(pick)
            return
        if pick is None:
            host.picker.click(None, ctrl=False)  # empty space: clears the selection like everywhere
            return
        if pick.kind not in MEASURABLE:
            return
        host.selection.toggle(pick)  # in and out without Ctrl

    def _click_point(self, x: float, y_top: float) -> None:
        point = self.host.snap_point(x, y_top)
        if point is None:
            return
        if len(self.points) >= 2:
            self._remember_last()
            self.points = []
        self.points.append(point)
        self.refresh()

    def _choose_plane(self, pick: Pick | None) -> None:
        entry = self.host.resolve(pick) if pick is not None and pick.kind in MEASURABLE else None
        plane = plane_of(entry.item) if entry is not None else None
        if entry is None or plane is None:
            self.window.statusBar().showMessage("投影於：請點選平面或基準面（Esc 取消）", 6000)
            return
        self.awaiting_plane = False
        self.projection = "face"
        self.projection_plane = plane
        self.projection_name = entry.name
        if self.panel is not None:
            self.panel.set_projection("face", entry.name)
        self.refresh()
