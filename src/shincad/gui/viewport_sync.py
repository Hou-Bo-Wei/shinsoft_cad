"""Keeps the viewport showing the controller's part shape."""

from __future__ import annotations

import logging

from shincad.gui.document_controller import DocumentController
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
        controller.replaced.connect(self._reset)
        controller.changed.connect(self.update)
        self.update()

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
