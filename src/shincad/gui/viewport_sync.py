"""Keeps the viewport showing the controller's part shape."""

from __future__ import annotations

import logging

import numpy as np

from shincad.core.materials import Material, MaterialError
from shincad.gui.document_controller import DocumentController
from shincad.gui.reference_display import RefAxisItem, RefPlaneItem
from shincad.gui.sketch.render import SketchWireDisplay, sketch_wire_polylines
from shincad.gui.thread_display import ThreadDisplay
from shincad.gui.viewport import ViewportWidget
from shincad.sketch.features import effective_sketch_data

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
        self._fit_next = False
        self.wires = SketchWireDisplay(viewport.scene.renderer)
        self.threads = ThreadDisplay(viewport.scene.renderer)
        self._thread_cache: tuple | None = None  # (shape the marks belong to, marks)
        self._selected_sketch: str | None = None
        self._hidden_sketch: str | None = None
        #: Called after every redraw of the shape (the 3D picker refreshes itself here).
        self.after_update: list = []
        controller.replaced.connect(self._reset)
        controller.changed.connect(self.update)
        controller.display_changed.connect(self.update)
        controller.flat_changed.connect(self._flat_changed)
        controller.view_changed.connect(self.apply_view)
        self.update()

    # -- sketch wires -------------------------------------------------------------------

    def set_selected_sketch(self, feature_id: str | None) -> None:
        """The sketch feature selected in the tree is always drawn (highlighted)."""
        if feature_id != self._selected_sketch:
            self._selected_sketch = feature_id
            self.refresh_wires()
            self._notify_after_update()
            self.viewport.render()

    def set_hidden_sketch(self, feature_id: str | None) -> None:
        """The sketch being edited is drawn by the editor, not as a wire."""
        self._hidden_sketch = feature_id
        self.refresh_wires()
        self._notify_after_update()

    def wire_sketch_ids(self) -> list[str]:
        """Feature ids of the sketches currently drawn as wires."""
        return [feature_id for feature_id, _, _ in self._wire_entries()]

    def wire_polylines(self) -> dict[str, list[np.ndarray]]:
        """3D polylines of the sketches drawn as wires, by feature id (for picking)."""
        return {
            feature_id: [np.asarray(p, dtype=float) for p in sketch_wire_polylines(data)]
            for feature_id, data, _ in self._wire_entries()
        }

    def _wire_entries(self) -> list[tuple[str, dict, bool]]:
        part = self.controller.part
        if part is None or self.controller.document.is_hidden("sketches") or self.controller.flat_mode:
            return []
        consumed = {f.params.get("sketch") for f in part.features if f.type in ("extrude", "base_flange", "sketched_bend") and not f.suppressed}
        for f in part.features:
            if f.suppressed:
                continue
            if f.type == "sweep":
                consumed.update((f.params.get("profile"), f.params.get("path")))
            elif f.type == "loft" and isinstance(f.params.get("profiles"), list):
                consumed.update(f.params["profiles"])
            if f.type in ("sweep", "loft") and isinstance(f.params.get("guides"), list):
                consumed.update(f.params["guides"])
            elif f.type in ("curve_pattern", "sketch_pattern", "rib", "wrap", "split_line"):
                consumed.add(f.params.get("sketch"))
            elif f.type == "structural_member":
                consumed.update(g.get("sketch") for g in f.params.get("groups", []) if isinstance(g, dict))
        entries = []
        for feature in part.features:
            if feature.type not in ("sketch", "sketch3d") or feature.suppressed or feature.id == self._hidden_sketch:
                continue
            status = part.statuses.get(feature.id)
            if status is not None and status.state in ("suppressed", "rolled_back"):
                continue
            highlighted = feature.id == self._selected_sketch
            if feature.id in consumed and not highlighted:
                continue
            data = feature.params.get("sketch")
            if isinstance(data, dict):
                if feature.type == "sketch":  # a 3D sketch stores its solved positions as they are
                    data = effective_sketch_data(feature.params, part.resolved.get(feature.id))
                entries.append((feature.id, data, highlighted))
        return entries

    def refresh_wires(self) -> None:
        self.wires.set_sketches([(data, highlighted) for _, data, highlighted in self._wire_entries()])

    def refresh_threads(self) -> None:
        """Cosmetic threads (裝飾螺紋, tapped holes) of the part as dashed marks; computed once per rebuilt shape."""
        part = self.controller.part
        shape = None if part is None else part.shape
        if part is None or shape is None or self.controller.flat_mode or self.controller.document.is_hidden("threads"):
            self.threads.set_marks([])
            return
        cached = self._thread_cache
        signature = tuple(
            (f.id, f.suppressed, repr(f.params)) for f in part.features if f.type in ("hole", "cosmetic_thread", "thread")
        )
        if cached is None or cached[0] is not shape or cached[2] != signature:
            from shincad.core.thread_features import thread_marks

            try:
                marks = thread_marks(part)
            except Exception:  # noqa: BLE001  (a decoration must never break the display)
                _logger.exception("could not compute the cosmetic threads")
                marks = []
            cached = self._thread_cache = (shape, marks, signature)
        self.threads.set_marks(cached[1])

    def _flat_changed(self) -> None:
        """The flat pattern replaces (or gives back) the folded part: frame the new shape."""
        self._fit_next = True
        self.update()

    def _reset(self) -> None:
        self._had_shape = False
        self._fit_next = True

    def update(self) -> None:
        part = self.controller.part
        # what is drawn may be an earlier state of the part while a feature form is open;
        # the camera only follows the part's own shape
        has_shape = part is not None and part.shape is not None
        shape = self.controller.display_shape
        try:
            # first shape after an empty view fits; losing the last shape goes back to the default view
            fit = self._fit_next or has_shape != self._had_shape
            self.viewport.set_shape(shape, fit=fit, color=self.body_color(part), looks=self.part_looks(part, shape))
        except Exception:  # noqa: BLE001  (a display failure must not break editing)
            _logger.exception("could not display the part shape")
            self.viewport.set_shape(None, fit=False)
            has_shape = False
        self._had_shape = has_shape
        self._fit_next = False
        self.refresh_wires()
        self.refresh_threads()
        self.apply_view(render=False)
        self.viewport.render()

    @staticmethod
    def part_looks(part, shape):  # type: ignore[no-untyped-def]
        """The part's 外觀 (finish of the part and of single bodies / faces); ``None`` when it has none to show."""
        if part is None or shape is None:
            return None
        if not (part.appearances or part.material):
            return None
        from shincad.core.appearance import resolve_looks

        try:
            return resolve_looks(part, shape)
        except Exception:  # noqa: BLE001  (a finish must never stop the model from showing)
            _logger.exception("could not resolve the appearances")
            return None

    @staticmethod
    def body_color(part) -> tuple[float, float, float] | None:  # type: ignore[no-untyped-def]
        """Display colour of the part: its override, else its material's colour, else None (the default grey-blue)."""
        if part is None:
            return None
        try:
            if part.color_override:
                return Material(name="-", density=1.0, color=part.color_override).rgb
            if part.material:
                return Material.from_dict(part.material).rgb
        except MaterialError:
            return None
        return None

    def _notify_after_update(self) -> None:
        for callback in self.after_update:
            callback()

    # -- datum and reference geometry ---------------------------------------------------

    def apply_view(self, *, render: bool = True) -> None:
        """Show the standard datum items and the reference geometry as the document says."""
        controller = self.controller
        document = controller.document
        scene = self.viewport.scene
        for name in ("top", "front", "right"):
            scene.datum.set_plane_visible(name, not document.is_hidden(name))
        scene.datum.set_visible("origin", not document.is_hidden("origin"))
        scene.datum.set_visible("axes", not document.is_hidden("axes"))
        if render:  # update() has just redrawn the wires itself
            self.refresh_wires()  # 隱藏/顯示項目 → 檢視草圖
        planes: list[RefPlaneItem] = []
        axes: list[RefAxisItem] = []
        part = controller.part
        if part is not None and not document.is_hidden("reference"):
            for feature in part.features:
                data = part.resolved.get(feature.id)
                if data is None or document.is_hidden(feature.id):
                    continue
                if feature.type == "ref_plane" and data.get("kind") == "plane":
                    planes.append(
                        RefPlaneItem(feature.id, tuple(data["origin"]), tuple(data["x_dir"]), tuple(data["y_dir"]))
                    )
                elif feature.type == "ref_axis" and data.get("kind") == "axis":
                    axes.append(RefAxisItem(feature.id, tuple(data["origin"]), tuple(data["direction"])))
        bounds = scene.model_bounds()
        center = (0.0, 0.0, 0.0)
        if bounds is not None:
            center = tuple((bounds[2 * i] + bounds[2 * i + 1]) / 2.0 for i in range(3))  # type: ignore[assignment]
        scene.reference.set_items(planes, axes, center, scene.datum.half_extent)
        self._notify_after_update()
        if render:
            self.viewport.render()
