"""SolidWorks-style highlights while a feature PropertyManager is open (Wave BB).

Two things are drawn in the 3D view, both from the open form (``PropertyPanel``):

* **selection boxes**: what each box holds is highlighted in its own colour, the active box in a strong one, edges as
  thick lines drawn over the faces; an entry taken out of a box loses its highlight at once;
* **preview**: the part of the result the feature touches in yellow (``feature_preview`` decides what that is), built on a
  worker thread a short moment after the last change; an older request is dropped as soon as the values change again.

One module serves every feature: a feature without a preview of its own still gets the selection highlights.
"""

from __future__ import annotations

import logging

import numpy as np
from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtGui import QKeySequence, QShortcut

from shincad.gui.feature_preview import PreviewData, PreviewOutcome, compute_preview
from shincad.gui.highlight import Color, HighlightLayer
from shincad.gui.pick_scene import Geometry
from shincad.gui.property_panel import pick_for_reference
from shincad.gui.selection import Pick
from shincad.gui.sketch.render import sketch_wire_polylines
from shincad.kernel import references as kernel_refs
from shincad.sketch.features import effective_sketch_data

_logger = logging.getLogger("shincad.gui")

#: The box being filled, and the colours of the other boxes (in form order).
ACTIVE_COLOR: Color = (0.05, 0.50, 1.0)
BOX_COLORS: tuple[Color, ...] = (
    (0.70, 0.30, 0.90),
    (0.15, 0.72, 0.35),
    (0.00, 0.74, 0.80),
    (0.95, 0.35, 0.65),
    (0.62, 0.52, 0.12),
)
#: The preview: yellow material / faces and yellow edges; removed material is orange so it reads as a cut.
YELLOW: Color = (1.0, 0.86, 0.0)
CUT_COLOR: Color = (1.0, 0.42, 0.10)
#: The model is faded to this while a preview that lies inside it is shown.
DIM_OPACITY = 0.25
#: Preview kinds that need the model faded (the new faces / removed material lie inside the old shape).
DIMMING_KINDS = ("faces", "removed", "result")

#: Which reference kinds of a selection box a pick of each kind can fill (the pre-highlight follows it).
FILLS = {
    "face": {"face", "body", "surface", "feature"},
    "edge": {"edge"},
    "vertex": {"vertex"},
    "body": {"body"},
    "surface": {"surface"},
    "datum_plane": {"datum"},
    "ref_plane": {"plane_feature"},
    "ref_axis": {"axis_feature"},
    "sketch": {"sketch"},
    "feature": {"feature"},
}


def pick_for_any_reference(ref: dict, shape) -> Pick | None:  # type: ignore[no-untyped-def]
    """The pick that a persistent reference of any kind names right now (None: gone, or nothing to draw)."""
    kind = ref.get("kind")
    try:
        if kind == "datum":
            return Pick("datum_plane", key=str(ref.get("name")))
        if kind == "plane_feature":
            return Pick("ref_plane", key=str(ref.get("feature")))
        if kind == "axis_feature":
            return Pick("ref_axis", key=str(ref.get("feature")))
        if kind == "sketch":
            return Pick("sketch", key=str(ref.get("feature")))
        if kind == "vertex" and shape is not None:
            return Pick("vertex", kernel_refs.resolve_vertex_reference(shape, ref))
    except Exception:  # noqa: BLE001
        return None
    if shape is None:
        return None
    return pick_for_reference(ref, shape)


class _Signals(QObject):
    done = Signal(int, object)


class _Job(QRunnable):
    """One trial rebuild on the worker thread; the result goes back to the UI thread through a signal."""

    def __init__(self, signals: _Signals, current, generation: int, snapshot: dict, request: tuple) -> None:  # type: ignore[no-untyped-def]
        super().__init__()
        self.setAutoDelete(True)
        self._signals = signals
        self._current = current
        self._generation = generation
        self._snapshot = snapshot
        self._request = request

    def run(self) -> None:
        if self._current() != self._generation:
            outcome = PreviewOutcome(None, cancelled=True)
        else:
            try:
                outcome = compute_preview(
                    self._snapshot, *self._request, cancel=lambda: self._current() != self._generation
                )
            except BaseException as exc:  # noqa: BLE001  (never let a worker die silently)
                outcome = PreviewOutcome(None, f"預覽失敗：{exc}")
        try:
            self._signals.done.emit(self._generation, outcome)
        except RuntimeError:  # the window is gone
            pass


class FeatureHighlight(QObject):
    """Draws the box highlights and the preview of the feature form of ``window`` and builds the previews."""

    def __init__(self, window) -> None:  # type: ignore[no-untyped-def]
        super().__init__(window)
        self.window = window
        self.panel = window.property_panel
        self.controller = window.controller
        self.viewport = window.viewport
        self.picker = window.picker
        self._renderer = window.viewport.scene.renderer
        self._box_layers: list[HighlightLayer] = []
        self._signature: tuple | None = None
        self._generation = 0
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)  # one OCC rebuild at a time: the kernel is the bottleneck
        self._signals = _Signals(self)
        self._signals.done.connect(self._on_done)
        #: The kind of the preview on screen (tests and tooling); None: none.
        self.preview_kind: str | None = None

        self.panel.preview_runner = self
        self.panel.highlights_changed.connect(self.refresh_boxes)
        self.panel.preview_changed.connect(self._on_preview_changed)
        window.viewport_sync.after_update.append(self._after_update)
        self.picker.hover_filter = self._hover_fits
        self.picker.click_hooks.append(self._on_click)
        self.picker.escape_hooks.append(self._on_escape)
        shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self.panel)
        shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        shortcut.activated.connect(self._on_escape)
        self._escape = shortcut

    # -- selection boxes ---------------------------------------------------------------------------

    def box_layer_count(self) -> int:
        """How many box highlight layers currently show something (tests and tooling)."""
        return sum(1 for layer in self._box_layers if not layer.empty)

    def box_highlight(self, index: int) -> HighlightLayer | None:
        return self._box_layers[index] if index < len(self._box_layers) else None

    def _after_update(self) -> None:
        self._signature = None  # the model changed: the references resolve to new faces and edges
        self.refresh_boxes()

    def refresh_boxes(self) -> None:
        """Redraw what the selection boxes of the open form hold."""
        panel = self.panel
        entries = panel.highlight_entries() if panel.mode != "idle" else []
        shape = self.controller.display_shape
        signature = (id(shape), tuple((key, repr(refs), active) for key, refs, active in entries))
        if signature == self._signature:
            return
        self._signature = signature
        self.picker.set_hover(None)  # what fits the active box may have changed: the next mouse move decides again
        colors = iter(BOX_COLORS * 4)
        while len(self._box_layers) < len(entries):
            self._box_layers.append(HighlightLayer(self._renderer, ACTIVE_COLOR, fill_opacity=0.5, line_width=5.0, offset=-5.0))
        for index, layer in enumerate(self._box_layers):
            if index >= len(entries):
                layer.set_geometry([])
                continue
            key, refs, active = entries[index]
            other = next(colors)
            layer.set_color(ACTIVE_COLOR if active else other)
            layer.actors()[1].GetProperty().SetLineWidth(6.0 if active else 4.0)
            layer.set_geometry([g for g in (self._geometry(ref, shape) for ref in refs) if g is not None])
        self.viewport.render()

    def _geometry(self, ref: dict, shape) -> Geometry | None:  # type: ignore[no-untyped-def]
        pick = pick_for_any_reference(ref, shape)
        if pick is None:
            return None
        geometry = self.picker.scene.geometry(pick)
        if pick.kind == "sketch" and not geometry.lines:
            return self._sketch_geometry(pick.key)
        return geometry

    def _sketch_geometry(self, feature_id: str) -> Geometry | None:
        """The wire of a sketch the 3D view does not draw itself (a sketch an extrude consumed is hidden)."""
        part = self.controller.part
        try:
            feature = part.find(feature_id)
            data = feature.params.get("sketch")
            if feature.type == "sketch":
                data = effective_sketch_data(feature.params, part.resolved.get(feature.id))
            if not isinstance(data, dict):
                return None
            return Geometry(lines=[np.asarray(p, dtype=float) for p in sketch_wire_polylines(data)])
        except Exception:  # noqa: BLE001
            return None

    def _hover_fits(self, pick: Pick) -> bool:
        """The orange pre-highlight only marks what the active selection box takes."""
        spec = self.panel.active_box_spec()
        if spec is None:
            return True
        fills = FILLS.get(pick.kind)
        return fills is None or bool(fills & set(spec.accepts))

    def _on_click(self, pick: Pick, ctrl: bool) -> bool:
        return self.panel.toggle_pick_in_active_box(pick)

    def _on_escape(self) -> bool:
        """Esc cancels the open feature form and everything it showed."""
        if self.panel.mode == "idle":
            return False
        self.panel.cancel()
        return True

    # -- preview -------------------------------------------------------------------------------------

    def has_preview(self) -> bool:
        return self.viewport.scene.has_preview()

    def invalidate(self) -> None:
        """The form changed: a preview being built is out of date (the one on screen stays until the new one is ready)."""
        self._generation += 1

    def run_now(self, request: tuple) -> tuple[object, str]:
        """Build the preview right here (``refresh_preview``); returns ``(shape, message)``."""
        part = self.controller.part
        self._generation += 1
        if part is None:
            return None, "沒有零件"
        if part.rollback is not None:
            return None, "回溯棒不在最後時不提供預覽"
        with self.controller.busy.guard():
            outcome = compute_preview(part.to_dict(), *request)
        self._show(outcome)
        return (outcome.data.shape if outcome.data is not None else None), outcome.message

    def start(self, request: tuple) -> None:
        """Build the preview on the worker thread; ``PropertyPanel.finish_preview`` gets the outcome."""
        part = self.controller.part
        self._generation += 1
        if part is None or part.rollback is not None:
            self.panel.finish_preview(None, "沒有零件" if part is None else "回溯棒不在最後時不提供預覽")
            return
        self._pool.start(_Job(self._signals, lambda: self._generation, self._generation, part.to_dict(), request))

    def _on_done(self, generation: int, outcome: PreviewOutcome) -> None:
        if generation != self._generation or outcome.cancelled or self.panel.mode == "idle":
            return
        self._show(outcome)
        self.panel.finish_preview(outcome.data.shape if outcome.data is not None else None, outcome.message)

    def _on_preview_changed(self, shape) -> None:  # type: ignore[no-untyped-def]
        """The form emits None when it closes, switches or fails: nothing of a preview may stay."""
        if shape is None:
            self._generation += 1
            self._clear_preview()

    def _clear_preview(self) -> None:
        self.preview_kind = None
        if self.viewport.scene.has_preview():
            self.viewport.set_preview_actors([])

    def _show(self, outcome: PreviewOutcome) -> None:
        data = outcome.data
        if data is None or (data.fill is None and not data.lines):
            self._clear_preview()
            return
        self.show_preview(data)

    def show_preview(self, data: PreviewData) -> None:
        """Draw ``data``: translucent fill (yellow, orange for removed material) and thick yellow lines on top."""
        fill_color = CUT_COLOR if data.kind == "removed" else YELLOW
        fill = HighlightLayer(self._renderer, fill_color, fill_opacity=0.42, line_width=1.0, offset=-2.0)
        lines = HighlightLayer(self._renderer, YELLOW, line_width=5.0, offset=-9.0)
        fill.set_geometry([Geometry(triangles=data.fill)] if data.fill is not None else [])
        lines.set_geometry([Geometry(lines=data.lines)] if data.lines else [])
        self.preview_kind = data.kind
        self.viewport.set_preview_actors(
            [*fill.actors(), *lines.actors()], DIM_OPACITY if data.kind in DIMMING_KINDS else None
        )

    # -- shutdown ------------------------------------------------------------------------------------

    def shutdown(self) -> None:
        """Drop pending previews and wait for the one being built (the window closes)."""
        self._generation += 1
        self._pool.clear()
        self._pool.waitForDone(5000)
        self._clear_preview()
