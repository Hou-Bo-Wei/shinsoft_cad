"""Mouse interaction in the assembly view: hover, select, and drag components within their mates."""

from __future__ import annotations

import logging
from collections.abc import Callable

import numpy as np
from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QKeySequence, QShortcut

from shincad.core.options import app_options
from shincad.assembly import nested
from shincad.assembly.drag import DragError, DragSession
from shincad.assembly.model import Assembly
from shincad.gui.assembly.picking import AssemblyPickScene, coarse_mesh, local_mesh
from shincad.gui.highlight import HOVER_COLOR, SELECT_COLOR, HighlightLayer
from shincad.gui.pick_scene import View, section_cut_planes
from shincad.gui.selection import Pick, SelectionModel
from shincad.gui.viewport import ViewportWidget

_logger = logging.getLogger("shincad.gui")

#: Radians of rotation per pixel while turning a component with the mouse.
ROTATE_PER_PIXEL = 0.012


class AssemblyPicker(QObject):
    """Selection of faces, edges, vertices and whole components, plus the drag tools."""

    def __init__(self, viewport: ViewportWidget, selection: SelectionModel) -> None:
        super().__init__(viewport)
        self.viewport = viewport
        self.selection = selection
        self.scene = AssemblyPickScene()
        self.scene.cut_provider = self._section_planes  # what a 剖面視角 cuts away cannot be picked
        self.enabled = True
        #: "move" drags the grabbed point, "rotate" turns the component about its centre.
        self.drag_tool = "move"
        self.drag_enabled = True
        #: A plain click adds to / removes from the selection (a form is collecting components).
        self.additive = False
        #: With ``additive``: a click on empty space keeps the selection (a stray click must not empty the form's box).
        self.keep_on_empty_click = False
        #: ``() -> Assembly`` the drag solves against (set by the window).
        self.assembly_source: Callable[[], Assembly] | None = None
        #: Called with the poses of every component while dragging.
        self.on_drag_poses: Callable[[dict[str, np.ndarray]], None] | None = None
        #: Called with (component id, final pose) when the drag ends.
        self.on_drag_finished: Callable[[str, np.ndarray], None] | None = None
        self.on_drag_error: Callable[[str], None] | None = None
        #: 碰撞偵測 of the drag tools: "off" | "stop" | "highlight". ``on_drag_collision(session)`` is called after
        #: every step (and with ``None`` when the drag ends) so the window can show the colliding regions.
        self.collision_mode = "off"
        self.on_drag_collision: Callable[[DragSession | None], None] | None = None
        self.on_clear: list[Callable[[], None]] = []
        #: ``() -> bool`` consulted first on Esc (a form to cancel, a placement); True means it took the key.
        self.on_escape: list[Callable[[], bool]] = []
        #: ``(x, y_top) -> bool`` consulted first on a mouse move without buttons; True means it took the move
        #: (the part being placed follows the cursor and nothing is highlighted).
        self.hover_override: Callable[[float, float], bool] | None = None
        #: ``(pick or None, x, y_top)`` for a right click (the component menu of the view).
        self.on_context_pick: Callable[[Pick | None, float, float], None] | None = None
        #: ``(component id) -> translation`` of the exploded view: what is drawn is the solved pose plus this.
        self.offset_of: Callable[[str], np.ndarray] | None = None
        #: ``(x, y_top) -> bool`` consulted first on a click; True means it took the click (placing a part).
        self.click_override: Callable[[float, float], bool] | None = None
        #: Drag of something other than a component (a route's via point): ``begin(x, y_top) -> bool`` is
        #: consulted first; when it takes the drag, ``handle_move(x, y_top)`` and ``handle_end()`` follow.
        self.handle_begin: Callable[[float, float], bool] | None = None
        self.handle_move: Callable[[float, float], None] | None = None
        self.handle_end: Callable[[], None] | None = None
        self._handle_active = False
        #: (component id, world point) of the face the last click landed on (a hole form takes its position from it).
        self.last_hit: tuple[str, np.ndarray] | None = None
        #: Wave AM: components drawn from cached triangles (輕量化): a click on them picks the whole component.
        self._coarse: set[str] = set()
        #: SmartMates: ``(source pick, target pick, x, y_top) -> None`` called when an Alt-drag ends on a second entity.
        self.on_smart_drop: Callable[[Pick, Pick, float, float], None] | None = None
        self._smart_source: Pick | None = None
        self._smart_target: Pick | None = None
        self._smart_pos = (0.0, 0.0)
        self._hover_target: Pick | None = None
        self._drag: DragSession | None = None
        self._drag_press: tuple[float, float] | None = None
        self._drag_shift = np.zeros(3)
        self._drag_rotates = False
        self._drag_plane: tuple[np.ndarray, np.ndarray] | None = None
        self._components: set[str] = set()
        renderer = viewport.scene.renderer
        self._hover_layer = HighlightLayer(renderer, HOVER_COLOR)
        self._select_layer = HighlightLayer(renderer, SELECT_COLOR)
        style = viewport.interaction_style
        style.on_left_click = self._on_click
        style.on_hover = self._on_hover
        style.on_right_click = self._on_right_click
        style.on_left_drag_begin = self._begin_drag
        style.on_left_drag = self._drag_to
        style.on_left_drag_end = self._end_drag
        style.on_right_drag_begin = self._begin_right_drag
        style.on_right_drag_move = self._drag_to
        style.on_right_drag_end = self._end_drag
        self._style = style
        self._escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), viewport)
        self._escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._escape.activated.connect(self._on_escape)
        selection.changed.connect(self._update_selection_layer)

    # -- content -----------------------------------------------------------------------------

    def _section_planes(self) -> list:
        return section_cut_planes(self.viewport)

    def refresh(
        self, shapes: dict, poses: dict[str, np.ndarray], datums: list | None = None, shown: set | None = None,
        curves: dict[Pick, np.ndarray] | None = None, coarse: dict | None = None,
    ) -> None:
        """Rebuild what can be picked from the drawn components (``poses`` as drawn; ``datums``: reference geometry).

        ``coarse`` maps components that are only drawn from cached triangles (輕量化) to those ``(vertices, triangles)``."""
        items = []
        self._coarse = set()
        for cid, (vertices, triangles) in (coarse or {}).items():
            if cid in poses and shapes.get(cid) is None:
                items.append((cid, coarse_mesh(vertices, triangles), poses[cid]))
                self._coarse.add(cid)
        for cid, shape in shapes.items():
            if shape is None or cid not in poses:
                continue
            try:
                items.append((cid, local_mesh(shape), poses[cid]))
            except Exception:  # noqa: BLE001  (picking must never break the display)
                _logger.exception("could not prepare component %s for picking", cid)
        self.scene.set_components(items)
        self.scene.set_datum_items(datums or [], shown or set())
        self.scene.set_curves(curves or {})
        self._components = {cid for cid, _, _ in items}
        self.selection.retain(self._still_valid)
        self._hover_target = None
        self._draw_hover()
        self._update_selection_layer()

    def _still_valid(self, pick: Pick) -> bool:
        if pick.kind == "component":
            return pick.key in self._components or (nested.is_nested(pick.key) and nested.top_id(pick.key) in self._components)
        if pick.kind == "curve":
            return self.scene.has_datum(pick)
        if pick.kind in ("datum_plane", "origin", "ref_plane", "ref_axis"):
            return self.scene.has_datum(pick)
        return self.scene.to_global_pick(pick) is not None

    # -- picking -------------------------------------------------------------------------------

    def pick_at(self, x: float, y_top: float) -> Pick | None:
        view = View(self.viewport.scene.renderer)
        found = self.scene.pick_component(view, x, view.height - 1 - y_top)
        if found is not None and found.kind == "face" and found.key in self._coarse:
            return Pick("component", key=found.key)  # nothing finer is known until the component is resolved
        return found

    def is_coarse(self, component_id: str) -> bool:
        return component_id in self._coarse

    def _safe_pick(self, x: float, y_top: float) -> Pick | None:
        try:
            return self.pick_at(x, y_top)
        except Exception:  # noqa: BLE001
            _logger.exception("picking failed")
            return None

    def _on_hover(self, x: float, y_top: float) -> None:
        if self.hover_override is not None and self.hover_override(x, y_top):
            return
        if self.enabled and self._drag is None:
            self.set_hover(self._safe_pick(x, y_top))

    @property
    def hover_target(self) -> Pick | None:
        """What is under the cursor now."""
        return self._hover_target

    def set_hover(self, pick: Pick | None) -> None:
        if pick == self._hover_target:
            return
        self._hover_target = pick
        self._draw_hover()

    def _draw_hover(self) -> None:
        target = self._hover_target
        shown = target if target is not None and target not in self.selection else None
        self._hover_layer.set_geometry([] if shown is None else [self.scene.geometry_of(shown)])
        self.viewport.render()

    def _on_click(self, x: float, y_top: float) -> None:
        self.last_hit = None
        try:
            view = View(self.viewport.scene.renderer)
            hit = self.scene.face_point_of(view, x, view.height - 1 - y_top)
            if hit is not None:
                self.last_hit = (hit[0], np.array(hit[1], dtype=float))
        except Exception:  # noqa: BLE001
            _logger.exception("could not read the clicked point")
        if self.click_override is not None and self.click_override(x, y_top):
            return
        if self.enabled:
            self.click(self._safe_pick(x, y_top), ctrl=self._style.control_down())

    def _on_right_click(self, x: float, y_top: float) -> None:
        if self.enabled and self.on_context_pick is not None:
            self.on_context_pick(self._safe_pick(x, y_top), x, y_top)

    def click(self, pick: Pick | None, *, ctrl: bool = False) -> None:
        """Apply a click on ``pick`` (None = empty space) to the selection."""
        if pick is None:
            if self.additive and self.keep_on_empty_click:
                return
            if not ctrl:
                self.selection.clear()
                self._announce_clear()
        elif ctrl or self.additive:
            self.selection.toggle(pick)
        else:
            self.selection.set([pick])

    def _on_escape(self) -> None:
        for handler in list(self.on_escape):
            if handler():
                return
        if self.enabled:
            self.selection.clear()
            self._announce_clear()

    def _announce_clear(self) -> None:
        for callback in list(self.on_clear):
            callback()

    def _update_selection_layer(self) -> None:
        if self.enabled:
            self._select_layer.set_geometry([self.scene.geometry_of(p) for p in self.selection.items()])
        self._draw_hover()

    def hide_highlights(self) -> None:
        """Hide the hover and selection highlights until the next ``refresh`` (components are gliding to new poses)."""
        self.set_hover(None)
        self._select_layer.set_geometry([])
        self.viewport.render()

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        self._escape.setEnabled(enabled)
        if not enabled:
            self.set_hover(None)
            self._select_layer.set_geometry([])
        else:
            self._update_selection_layer()
        self.viewport.render()

    # -- dragging components ----------------------------------------------------------------------

    @property
    def dragging(self) -> bool:
        return self._drag is not None

    def _begin_drag(self, x: float, y_top: float) -> bool:
        if self.enabled and self.on_smart_drop is not None and self._style.alt_down():
            source = self._safe_pick(x, y_top)  # SmartMates: Alt-drag a face / edge / vertex onto another component's
            if source is not None and source.kind in ("face", "edge", "vertex"):
                self._smart_source, self._smart_target = source, None
                self.set_hover(None)
                return True
        if self.enabled and self.handle_begin is not None and self.handle_begin(x, y_top):
            self._handle_active = True
            self.set_hover(None)
            return True
        return bool(self._start_component_drag(x, y_top, rotate=self.drag_tool == "rotate" or self._style.shift_down()))

    def _begin_right_drag(self, x: float, y_top: float) -> bool | str:
        """Right-button drag per the 組合件右鍵拖曳 option: turn the component under the cursor, else orbit the view."""
        mode = app_options().options.assembly_right_drag
        if mode == "gesture":
            return False
        if mode == "rotate_component":
            started = self._start_component_drag(x, y_top, rotate=True)
            if started is None:
                return True  # a fixed / fully defined component: the hint is shown, nothing moves
            if started:
                return True
        return "orbit"

    def _start_component_drag(self, x: float, y_top: float, *, rotate: bool) -> bool | None:
        """Start moving (or turning) the component under the cursor: True when started, False when there is none,
        None when there is one but it cannot move (the reason went to ``on_drag_error``)."""
        if not (self.enabled and self.drag_enabled) or self.assembly_source is None:
            return False
        view = View(self.viewport.scene.renderer)
        hit = self.scene.face_point_of(view, x, view.height - 1 - y_top)
        if hit is None:
            return False
        cid, point = hit
        shift = self.offset_of(cid) if self.offset_of is not None else np.zeros(3)
        self._drag_shift = np.array(shift, dtype=float)
        try:
            self._drag = DragSession(
                self.assembly_source(), cid, np.array(point) - self._drag_shift, collision=self.collision_mode
            )
        except DragError as exc:
            if self.on_drag_error is not None:
                self.on_drag_error(str(exc))
            return None
        self._drag_press = (x, view.height - 1 - y_top)
        self._drag_rotates = rotate  # the rotate tool, Shift+left drag or a right drag turns it
        origin = np.array(point)
        self._drag_plane = (origin, view.direction.copy())
        self.set_hover(None)
        return True

    def _drag_to(self, x: float, y_top: float) -> None:
        if self._smart_source is not None:
            self._smart_pos = (x, y_top)
            target = self._safe_pick(x, y_top)
            self._smart_target = target if target is not None and target.kind in ("face", "edge", "vertex") and target.key != self._smart_source.key else None
            self.set_hover(self._smart_target)
            return
        if self._handle_active:
            if self.handle_move is not None:
                self.handle_move(x, y_top)
            return
        drag = self._drag
        if drag is None:
            return
        view = View(self.viewport.scene.renderer)
        y = view.height - 1 - y_top
        try:
            if self._drag_rotates:
                assert self._drag_press is not None
                dx, dy = x - self._drag_press[0], y - self._drag_press[1]
                camera = self.viewport.scene.renderer.GetActiveCamera()
                up = np.array(camera.GetViewUp(), dtype=float)
                right = np.cross(view.direction, up)
                right /= np.linalg.norm(right)
                poses = drag.rotate_by(ROTATE_PER_PIXEL * (dx * up - dy * right))
            else:
                assert self._drag_plane is not None
                origin, normal = self._drag_plane
                ray_origin, ray_dir = view.ray(x, y)
                denominator = float(ray_dir @ normal)
                if abs(denominator) < 1e-9:
                    return
                target = ray_origin + ray_dir * float((origin - ray_origin) @ normal / denominator)
                poses = drag.drag_to(target - self._drag_shift)
        except Exception:  # noqa: BLE001  (a failed step just leaves the component where it was)
            _logger.exception("drag step failed")
            return
        if self.on_drag_poses is not None:
            self.on_drag_poses(poses)
        if self.on_drag_collision is not None:
            self.on_drag_collision(drag)

    def _end_drag(self) -> None:
        if self._smart_source is not None:
            source, target, self._smart_source, self._smart_target = self._smart_source, self._smart_target, None, None
            self.set_hover(None)
            if target is not None and self.on_smart_drop is not None:
                self.on_smart_drop(source, target, *self._smart_pos)
            return
        if self._handle_active:
            self._handle_active = False
            if self.handle_end is not None:
                self.handle_end()
            return
        drag, self._drag = self._drag, None
        self._drag_plane = self._drag_press = None
        if drag is not None and self.on_drag_collision is not None:
            self.on_drag_collision(None)
        if drag is not None and self.on_drag_finished is not None:
            self.on_drag_finished(drag.component_id, drag.final_pose)
