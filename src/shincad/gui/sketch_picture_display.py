"""Sketch pictures (草圖圖片) shown in the 3D view too (wave AR): each picture is a textured quad on its sketch plane.

The pictures of the sketches in the feature tree are drawn unless the sketch is being edited (the sketch editor draws
them itself), the sketch is suppressed, or 檢視 → 顯示草圖圖片 is switched off (stored in the document's display state).
"""

from __future__ import annotations

import logging
import math

from shincad.gui import vtk_api as vtk
from shincad.gui.sketch.render import PictureSprite

__all__ = ["SKETCH_PICTURES_ITEM", "SketchPictureDisplay", "picture_quads"]

_logger = logging.getLogger("shincad.gui")

#: The ``datum_visibility_set`` item that shows or hides the pictures.
SKETCH_PICTURES_ITEM = "sketch_pictures"

Vec3 = tuple[float, float, float]


def picture_quads(part, hidden_sketch: str | None = None) -> list[tuple[str, list[Vec3], dict]]:  # type: ignore[no-untyped-def]
    """``(key, corner points, record)`` of every visible picture of the part's active sketches, in 3D."""
    from shincad.sketch.model import Sketch

    quads: list[tuple[str, list[Vec3], dict]] = []
    if part is None:
        return quads
    for feature in part.features:
        if feature.type != "sketch" or feature.suppressed or feature.id == hidden_sketch:
            continue
        data = feature.params.get("sketch")
        if not isinstance(data, dict) or not data.get("pictures"):
            continue
        status = part.statuses.get(feature.id)
        if status is not None and status.state in ("suppressed", "rolled_back"):
            continue
        plane_data = (part.resolved.get(feature.id) or {}).get("plane")
        try:
            sketch = Sketch.from_dict({**data, "plane": plane_data} if plane_data else data)
        except Exception:  # noqa: BLE001  (a decoration must never break the display)
            _logger.exception("could not read the pictures of sketch %s", feature.id)
            continue
        for picture_id, record in sketch.pictures.items():
            if not record.get("visible", True):
                continue
            cos, sin = math.cos(math.radians(record["angle"])), math.sin(math.radians(record["angle"]))
            half_w, half_h = record["width"] / 2.0, record["height"] / 2.0
            corners = [
                sketch.plane.to_3d(
                    record["x"] + cos * dx - sin * dy, record["y"] + sin * dx + cos * dy
                )
                for dx, dy in ((-half_w, -half_h), (half_w, -half_h), (half_w, half_h), (-half_w, half_h))
            ]
            quads.append((f"{feature.id}/{picture_id}", corners, dict(record)))
    return quads


class SketchPictureDisplay:
    """Draws the pictures of the part's sketches in the model view (one textured quad each)."""

    def __init__(self, renderer: vtk.vtkRenderer) -> None:
        self._renderer = renderer
        self._sprites: dict[str, PictureSprite] = {}
        self.shown: list[str] = []  # keys of the pictures currently drawn

    @property
    def actors(self) -> list[vtk.vtkActor]:
        return [s.actor for s in self._sprites.values()]

    def set_quads(self, quads: list[tuple[str, list[Vec3], dict]]) -> None:
        wanted = {key for key, _, _ in quads}
        for gone in [k for k in self._sprites if k not in wanted]:
            self._sprites.pop(gone).remove()
        self.shown = []
        for key, corners, record in quads:
            sprite = self._sprites.get(key)
            if sprite is None:
                sprite = self._sprites[key] = PictureSprite(self._renderer)
            if sprite.show_picture(corners, record):
                self.shown.append(key)


class SketchPictureView:
    """The wiring: redraw after every model update, and the 檢視 → 顯示草圖圖片 switch."""

    def __init__(self, window) -> None:  # type: ignore[no-untyped-def]
        from shincad.gui.actions import make_action

        self.window = window
        self.display = SketchPictureDisplay(window.viewport.scene.renderer)
        self.action = make_action(
            window, "顯示草圖圖片", "sketch_picture",
            "在 3D 視圖中也顯示草圖的描圖圖片（圖片貼在草圖平面上）", self._toggled, checkable=True,
        )
        self.action.setChecked(True)
        for menu_action in window.menuBar().actions():
            if menu_action.text() == "檢視" and menu_action.menu() is not None:
                menu = menu_action.menu()
                actions = menu.actions()
                anchor = next((a for a in actions if a.menu() is window.visibility_menu), None)
                if anchor is not None and actions.index(anchor) + 1 < len(actions):
                    menu.insertAction(actions[actions.index(anchor) + 1], self.action)
                else:
                    menu.addAction(self.action)
        window.viewport_sync.after_update.append(self.refresh)

    def _toggled(self) -> None:
        self.window.set_item_visible(SKETCH_PICTURES_ITEM, self.action.isChecked())
        self.refresh()

    def refresh(self) -> None:
        controller = self.window.controller
        document = controller.document
        hidden = document.is_hidden(SKETCH_PICTURES_ITEM)
        if self.action.isChecked() == hidden:
            self.action.blockSignals(True)
            self.action.setChecked(not hidden)
            self.action.blockSignals(False)
        part = controller.part
        if hidden or part is None or controller.flat_mode:
            self.display.set_quads([])
        else:
            self.display.set_quads(picture_quads(part, self.window.viewport_sync._hidden_sketch))
        self.window.viewport.render()
