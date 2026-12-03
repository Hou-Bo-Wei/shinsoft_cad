"""3D picking in the normal (non-sketch) mode: hover, click, Ctrl+click, Esc.

``ModelPicker`` connects the viewport's mouse events to the ``PickScene`` and
the ``SelectionModel``, and draws the hover (orange) and selection (blue)
highlights.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QKeySequence, QShortcut

from shincad.gui.highlight import HOVER_COLOR, SELECT_COLOR, HighlightLayer
from shincad.gui.pick_scene import PickScene, View, section_cut_planes
from shincad.gui.selection import Pick, SelectionModel
from shincad.gui.viewport import ViewportWidget

_logger = logging.getLogger("shincad.gui")

STANDARD_PLANES = ("top", "front", "right")


class ModelPicker(QObject):
    """Mouse-driven selection of faces, edges, vertices and datum items."""

    def __init__(self, viewport: ViewportWidget, selection: SelectionModel, sync) -> None:  # type: ignore[no-untyped-def]
        super().__init__(viewport)
        self.viewport = viewport
        self.selection = selection
        self.sync = sync
        self.scene = PickScene()
        self.scene.cut_provider = self._section_planes  # what a 剖面視角 cuts away cannot be picked
        self.enabled = True
        #: Choosing a sketch plane: only faces and (all three standard) planes can be picked, planes by their inside.
        self.plane_mode = False
        #: While set, a left click on a face calls ``point_placer(face_index, world_point)``
        #: instead of changing the selection (hole placement).
        self.point_placer = None
        self._hover: Pick | None = None  # what is drawn as hovered
        self._hover_target: Pick | None = None  # what is under the cursor
        renderer = viewport.scene.renderer
        self._hover_layer = HighlightLayer(renderer, HOVER_COLOR)
        self._select_layer = HighlightLayer(renderer, SELECT_COLOR)
        self._shape_token: object = None
        style = viewport.interaction_style
        style.on_left_click = self._on_click
        style.on_hover = self._on_hover
        style.on_double_click = self._on_double_click
        style.on_right_click = self._on_right_click
        #: Called with the pick under a double click / right click (None over empty space).
        self.on_double_pick = None
        self.on_context_pick = None
        #: Called when the selection is cleared by a click on empty space or Esc.
        self.on_clear: list = []
        #: Wave BB: ``hover_filter(pick) -> bool`` limits the orange pre-highlight to what an open selection box takes;
        #: ``click_hooks`` get ``(pick, ctrl)`` first and return True when they used the click (no selection change);
        #: ``escape_hooks`` get Esc first and return True when they used it (the selection stays).
        self.hover_filter = None
        self.click_hooks: list = []
        self.escape_hooks: list = []
        self._style = style
        self._escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), viewport)
        self._escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._escape.activated.connect(self._on_escape)
        selection.changed.connect(self._update_selection_layer)

    # -- scene content -----------------------------------------------------------------

    def _section_planes(self) -> list:
        return section_cut_planes(self.viewport)

    def refresh(self) -> None:
        """Rebuild the pickable content from the part and what is currently drawn."""
        controller = self.sync.controller
        part = controller.part
        shape = controller.display_shape
        scene = self.viewport.scene
        if shape is not self._shape_token:
            try:
                self.scene.set_model(shape)
            except Exception:  # noqa: BLE001  (picking must never break the display)
                _logger.exception("could not prepare the model for picking")
                self.scene.set_model(None)
            self._shape_token = shape
            self.selection.discard_topology()
        # what can be picked follows the document's shown/hidden state, not the temporary
        # hiding of the datum planes while a sketch is edited
        document = controller.document
        datum = scene.datum
        planes: dict[Pick, list] = {}
        for name in STANDARD_PLANES:
            if self.plane_mode or not document.is_hidden(name):
                planes[Pick("datum_plane", key=name)] = datum.plane_corners(name)
        axes: dict[Pick, tuple] = {}
        for feature_id, corners in scene.reference.planes.items():
            planes[Pick("ref_plane", key=feature_id)] = corners
        for feature_id, segment in scene.reference.axes.items():
            axes[Pick("ref_axis", key=feature_id)] = segment
        self.scene.set_planes(planes)
        self.scene.set_axes(axes)
        self.scene.set_origin(None if document.is_hidden("origin") else (0.0, 0.0, 0.0))
        self.scene.set_wires(self.sync.wire_polylines())
        features = {f.id for f in part.features} if part is not None else set()
        # a selected sketch stays selected while its feature exists, even when it is not drawn
        # (suppressed); hidden or deleted datum items and reference geometry drop out
        self.selection.retain(
            lambda pick: pick.is_topology
            or self.scene.has(pick)
            or (pick.kind in ("sketch", "feature") and pick.key in features)
        )
        self._hover_target = None
        self._draw_hover()
        self._update_selection_layer()

    # -- picking -------------------------------------------------------------------------

    def pick_at(self, x: float, y_top: float) -> Pick | None:
        """The item under pixel (x, y) counted from the top-left of the 3D view."""
        renderer = self.viewport.scene.renderer
        view = View(renderer)
        if self.plane_mode:
            return self.scene.pick_plane_or_face(view, x, view.height - 1 - y_top)
        return self.scene.pick(view, x, view.height - 1 - y_top)

    def _on_hover(self, x: float, y_top: float) -> None:
        if not self.enabled:
            return
        try:
            pick = self.pick_at(x, y_top)
        except Exception:  # noqa: BLE001
            _logger.exception("hover picking failed")
            pick = None
        self.set_hover(pick)

    def set_hover(self, pick: Pick | None) -> None:
        if pick == self._hover_target:
            return
        self._hover_target = pick
        self._draw_hover()

    def _draw_hover(self) -> None:
        """Orange highlight of the item under the cursor (not when it is selected already)."""
        target = self._hover_target
        shown = target if target is not None and target not in self.selection else None
        if shown is not None and self.hover_filter is not None and not self.hover_filter(shown):
            shown = None
        self._hover = shown
        self._hover_layer.set_geometry([] if shown is None else [self.scene.geometry(shown)])
        self.viewport.render()

    def _on_click(self, x: float, y_top: float) -> None:
        if not self.enabled:
            return
        if self.point_placer is not None:
            self.place_point_at(x, y_top)
            return
        try:
            pick = self.pick_at(x, y_top)
        except Exception:  # noqa: BLE001
            _logger.exception("picking failed")
            return
        self.click(pick, ctrl=self._style.control_down())

    def _pick_or_none(self, x: float, y_top: float) -> Pick | None:
        try:
            return self.pick_at(x, y_top)
        except Exception:  # noqa: BLE001
            _logger.exception("picking failed")
            return None

    def _on_double_click(self, x: float, y_top: float) -> None:
        if self.enabled and self.point_placer is None and self.on_double_pick is not None:
            self.on_double_pick(self._pick_or_none(x, y_top))

    def _on_right_click(self, x: float, y_top: float) -> None:
        if self.enabled and self.point_placer is None and self.on_context_pick is not None:
            self.on_context_pick(self._pick_or_none(x, y_top))

    def place_point_at(self, x: float, y_top: float) -> bool:
        """Hand the face point under pixel (x, y) to ``point_placer``; False when there is none."""
        if self.point_placer is None:
            return False
        view = View(self.viewport.scene.renderer)
        try:
            hit = self.scene.face_point(view, x, view.height - 1 - y_top)
        except Exception:  # noqa: BLE001
            _logger.exception("point placement failed")
            return False
        if hit is None:
            return False
        return bool(self.point_placer(*hit))

    def click(self, pick: Pick | None, *, ctrl: bool = False) -> None:
        """Apply a click on ``pick`` (None = empty space) to the selection."""
        if pick is not None and any(hook(pick, ctrl) for hook in list(self.click_hooks)):
            return
        if pick is None:
            if not ctrl:
                self.selection.clear()
                self._announce_clear()
        elif ctrl:
            self.selection.toggle(pick)
        else:
            self.selection.set([pick])

    def _on_escape(self) -> None:
        if self.enabled and any(hook() for hook in list(self.escape_hooks)):
            return
        if self.enabled:
            self.selection.clear()
            self._announce_clear()

    def _announce_clear(self) -> None:
        for callback in list(self.on_clear):
            callback()

    # -- highlights ----------------------------------------------------------------------

    def _update_selection_layer(self) -> None:
        self._select_layer.set_geometry([self.scene.geometry(p) for p in self.selection.items()])
        self._draw_hover()

    def set_enabled(self, enabled: bool) -> None:
        """Turn picking off while a sketch is edited (and clear the hover)."""
        self.enabled = enabled
        # an enabled Esc shortcut would clash with the sketch editor's Esc action
        self._escape.setEnabled(enabled and not self.plane_mode)
        if not enabled:
            self.set_hover(None)
        self._select_layer.set_geometry(
            [self.scene.geometry(p) for p in self.selection.items()] if enabled else []
        )
        self.viewport.render()

    def set_plane_mode(self, flag: bool) -> None:
        """Start or end choosing a sketch plane (the Esc key is then the chooser's, not the picker's)."""
        if flag == self.plane_mode:
            return
        self.plane_mode = flag
        self._escape.setEnabled(self.enabled and not flag)
        self.refresh()
        self.set_hover(None)

    def hover(self) -> Pick | None:
        return self._hover

    @property
    def hover_target(self) -> Pick | None:
        """What is under the cursor now (also when it is selected, so not drawn as hovered)."""
        return self._hover_target
