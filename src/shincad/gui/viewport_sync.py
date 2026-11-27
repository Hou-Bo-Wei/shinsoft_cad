"""Keeps the viewport showing the controller's part shape."""

from __future__ import annotations

import logging

from shincad.gui.document_controller import DocumentController
from shincad.gui.sketch.render import SketchWireDisplay
from shincad.gui.viewport import ViewportWidget

_logger = logging.getLogger("shincad.gui")


class ViewportSync:
    """Shows ``controller.part.shape`` on every change.

    The camera is left alone, except that the first shape after an empty
    viewport (or after new/open) fits the view.
    """

    def __init__(self, controller: DocumentController, viewport: ViewportWidget) -> None:
        self.controller = controller
        self.viewport = viewport
        self._had_shape = False
        self.wires = SketchWireDisplay(viewport.scene.renderer)
        self._selected_sketch: str | None = None
        self._hidden_sketch: str | None = None
        controller.replaced.connect(self._reset)
        controller.changed.connect(self.update)
        self.update()

    # -- sketch wires -------------------------------------------------------------------

    def set_selected_sketch(self, feature_id: str | None) -> None:
        """The sketch feature selected in the tree is always drawn (highlighted)."""
        if feature_id != self._selected_sketch:
            self._selected_sketch = feature_id
            self.refresh_wires()
            self.viewport.render()

    def set_hidden_sketch(self, feature_id: str | None) -> None:
        """The sketch being edited is drawn by the editor, not as a wire."""
        self._hidden_sketch = feature_id
        self.refresh_wires()

    def wire_sketch_ids(self) -> list[str]:
        """Feature ids of the sketches currently drawn as wires."""
        return [feature_id for feature_id, _, _ in self._wire_entries()]

    def _wire_entries(self) -> list[tuple[str, dict, bool]]:
        part = self.controller.part
        if part is None:
            return []
        consumed = {f.params.get("sketch") for f in part.features if f.type == "extrude" and not f.suppressed}
        entries = []
        for feature in part.features:
            if feature.type != "sketch" or feature.suppressed or feature.id == self._hidden_sketch:
                continue
            status = part.statuses.get(feature.id)
            if status is not None and status.state in ("suppressed", "rolled_back"):
                continue
            highlighted = feature.id == self._selected_sketch
            if feature.id in consumed and not highlighted:
                continue
            data = feature.params.get("sketch")
            if isinstance(data, dict):
                entries.append((feature.id, data, highlighted))
        return entries

    def refresh_wires(self) -> None:
        self.wires.set_sketches([(data, highlighted) for _, data, highlighted in self._wire_entries()])

    def _reset(self) -> None:
        self._had_shape = False

    def update(self) -> None:
        part = self.controller.part
        shape = part.shape if part is not None else None
        try:
            self.viewport.set_shape(shape, fit=shape is not None and not self._had_shape)
        except Exception:  # noqa: BLE001  (a display failure must not break editing)
            _logger.exception("could not display the part shape")
            self.viewport.set_shape(None, fit=False)
            shape = None
        self._had_shape = shape is not None
        self.refresh_wires()
        self.viewport.render()
