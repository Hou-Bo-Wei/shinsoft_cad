"""評估 analysis tools of the part window: 剖面視角, 拔模分析, 底切分析, 曲率, 斑馬紋, 厚度分析 and 幾何檢查.

The engines are in ``kernel/analysis*.py``; the colours are drawn by ``analysis_display`` and the section by
``analysis_section``. Only one colour analysis runs at a time. Nothing here changes the document.
"""

from __future__ import annotations

import logging

import numpy as np
from PySide6.QtCore import QObject
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMainWindow

from shincad.gui.actions import make_action
from shincad.gui.analysis_display import (
    DRAFT_COLORS,
    UNDERCUT_COLORS,
    AnalysisDisplay,
    curvature_colors,
    curvature_range,
    thickness_colors,
)
from shincad.gui.analysis_panels import (
    AnalysisPanel,
    GeometryCheckDialog,
    draft_legend,
    place_near,
    undercut_legend,
)
from shincad.gui.analysis_section_ui import SectionTools
from shincad.gui.check_display import CheckView
from shincad.gui.selection import Pick
from shincad.kernel import analysis as an
from shincad.kernel.analysis_check import check_geometry
from shincad.kernel.errors import KernelError

_logger = logging.getLogger("shincad.gui")

LEGEND_OWNER = "analysis_legend"

#: mode -> (action text, icon, tooltip)
ANALYSES = {
    "draft": ("拔模分析", "draft_analysis", "依脫模方向與拔模角度，用顏色分出正拔模、負拔模、需要拔模與跨立面"),
    "undercut": ("底切分析", "undercut_analysis", "找出沿脫模方向兩側開模都碰不到的面（底切）"),
    "curvature": ("曲率", "curvature", "以顏色顯示曲面的曲率（紅＝凸、藍＝凹）"),
    "zebra": ("斑馬紋", "zebra", "以反射條紋檢視曲面的連續性與品質"),
    "thickness": ("厚度分析", "thickness", "沿法線向內量測壁厚，用顏色標出低於目標厚度的薄壁區"),
}


class AnalysisTools(QObject):
    """Owns the analysis actions, their panels and the colour display of the part window."""

    def __init__(self, window: QMainWindow) -> None:
        super().__init__(window)
        self.window = window
        self.viewport = window.viewport  # type: ignore[attr-defined]
        self.controller = window.controller  # type: ignore[attr-defined]
        self.section_tools = SectionTools(window, self.viewport, window.view_actions.normal_frame)  # type: ignore[attr-defined]
        self.display = AnalysisDisplay(self.viewport)
        self.actions: dict[str, QAction] = {}
        for mode, (text, icon_name, tip) in ANALYSES.items():
            action = make_action(window, text, icon_name, tip, lambda checked=False, m=mode: self._toggled(m, checked), checkable=True)
            self.actions[mode] = action
        self.check_action: QAction = make_action(
            window, "幾何檢查", "geometry_check", "檢查實體是否有無效的面或邊、過短的邊與未封閉的殼，並在清單中標示問題位置", self.check_geometry
        )
        self.panel: AnalysisPanel | None = None
        self.mode: str | None = None
        self.check_dialog: GeometryCheckDialog | None = None
        self._check_shape = None
        self.check_view = CheckView(self.viewport)
        self.last_result = None
        self._thickness = None  # fields of the last thickness run
        self._shown_shape = None
        self._meshes = None
        window.selection.changed.connect(self._selection_changed)  # type: ignore[attr-defined]

    # -- wiring --------------------------------------------------------------------------------------

    def attach(self, viewport_sync) -> None:  # type: ignore[no-untyped-def]
        """Follow the model: the section is re-applied after every redraw, a colour analysis is recomputed."""
        viewport_sync.after_update.append(self._after_update)

    def command_items(self) -> list:
        return [
            self.section_tools.action, None, *self.actions.values(), None, self.check_action,
        ]

    def menu_actions(self) -> list:
        return [self.section_tools.action, self.section_tools.edit_action, None, *self.actions.values(), None, self.check_action]

    def refresh_state(self) -> None:
        window = self.window
        frozen = window.sketch_editor.active or window.sketch3d_editor.active or self.controller.locked  # type: ignore[attr-defined]
        shape = self.controller.display_shape
        has_shape = shape is not None
        for action in (self.section_tools.action, self.section_tools.edit_action, *self.actions.values(), self.check_action):
            action.setEnabled(has_shape and not frozen)

    def _selection_changed(self) -> None:
        """A pull direction taken from the selection follows it."""
        panel = self.panel
        if panel is not None and panel.direction is not None and panel.direction.currentData() is None:
            self.recompute()

    def _after_update(self) -> None:
        self.section_tools.view.refresh()
        if self._check_shape is not None and self.controller.display_shape is not self._check_shape:
            self._check_shape = None
            self.check_view.clear()  # the model changed: the marked faces and edges no longer match it
            if self.check_dialog is not None:
                self.check_dialog.summary.setText("模型已變更，這份檢查結果已過期，請按「重新檢查」。")
        if self.mode is None:
            return
        shape = self.controller.display_shape
        if shape is self._shown_shape:
            return
        if shape is None:
            self.stop()
        elif self.mode == "thickness":
            self.display.clear()
            self._thickness = None
            if self.panel is not None:
                self.panel.result.setText("模型已變更，請按「分析」重新計算。")
            self._shown_shape = shape
        else:
            self.recompute()

    # -- starting and stopping ------------------------------------------------------------------------

    def _toggled(self, mode: str, checked: bool) -> None:
        if checked:
            self.start(mode)
        elif self.mode == mode:
            self.stop()

    def start(self, mode: str) -> bool:
        shape = self.controller.display_shape
        if shape is None:
            self.window.statusBar().showMessage("沒有實體可分析", 5000)  # type: ignore[attr-defined]
            self.actions[mode].setChecked(False)
            return False
        self.stop()
        self.mode = mode
        for key, action in self.actions.items():
            action.blockSignals(True)
            action.setChecked(key == mode)
            action.blockSignals(False)
        panel = AnalysisPanel(mode, self.window)
        panel.changed.connect(self.recompute)
        panel.run_requested.connect(self.run_thickness)
        panel.closed.connect(self._panel_closed)
        self.panel = panel
        place_near(panel, self.viewport)
        panel.show()
        if mode == "thickness":
            self.run_thickness()
        else:
            self.recompute()
        return True

    def stop(self) -> None:
        """Remove the colours and close the panel."""
        panel, self.panel = self.panel, None
        self.mode = None
        self._thickness = None
        self._shown_shape = None
        self._meshes = None
        self.last_result = None
        if panel is not None:
            panel.closed.disconnect(self._panel_closed)
            panel.close()
            panel.deleteLater()
        self.display.clear()
        self._view_legend(None, [])
        for action in self.actions.values():
            action.blockSignals(True)
            action.setChecked(False)
            action.blockSignals(False)

    def _view_legend(self, title: str | None, entries: list) -> None:
        """Wave BE: the colour key of a face-class analysis in the graphics area as well (it used to be only in the panel)."""
        notes = self.check_view.notes
        if notes.has(LEGEND_OWNER):
            notes.clear(LEGEND_OWNER)
        if title is not None and entries:
            notes.add_legend(LEGEND_OWNER, title, [(f"{text}（{count} 個面）", color) for text, color, count in entries])

    def _panel_closed(self) -> None:
        self.stop()  # the panel is gone: take the colours away with it

    # -- pull direction ----------------------------------------------------------------------------------

    def selected_direction(self) -> tuple[float, float, float] | None:
        """Direction of the selected planar face / plane (its outward normal) or straight edge; None if unsuitable."""
        window = self.window
        shape = self.controller.display_shape
        frame = window.view_actions.normal_frame()  # type: ignore[attr-defined]
        selection = window.selection  # type: ignore[attr-defined]
        edge = selection.first("edge")
        if edge is not None and shape is not None:
            try:
                item = shape.Edges()[edge.index]
                if item.geomType() == "LINE":
                    t = item.tangentAt(0.5)
                    return (t.x, t.y, t.z)
            except IndexError:
                pass
        if frame is not None:
            n = frame.normal
            return (n[0], n[1], n[2])
        return None

    def pull_direction(self) -> tuple[float, float, float] | None:
        panel = self.panel
        if panel is None:
            return None
        choice = panel.direction_choice()
        if choice is not None:
            return choice
        picked = self.selected_direction()
        if picked is None:
            panel.result.setText("請先選取一個平面、基準面或直線邊作為脫模方向。")
            return None
        if panel.reverse is not None and panel.reverse.isChecked():
            picked = (-picked[0], -picked[1], -picked[2])
        return picked

    # -- the analyses ----------------------------------------------------------------------------------

    def recompute(self) -> None:
        """Run the active colour analysis again with the panel's options (not 厚度: that has its own button)."""
        panel, mode = self.panel, self.mode
        shape = self.controller.display_shape
        if panel is None or mode is None or shape is None:
            return
        if mode == "thickness":
            self._recolor_thickness()
            return
        try:
            if mode in ("draft", "undercut"):
                direction = self.pull_direction()
                if direction is None:
                    return
                if self._meshes is None or self._shown_shape is not shape:
                    self._meshes = an.analysis_meshes(shape)
                if mode == "draft":
                    result = an.draft_analysis(shape, direction, panel.angle.value(), self._meshes)  # type: ignore[union-attr]
                    self.display.show_classes(self._meshes, result.classes, DRAFT_COLORS, "draft")
                    panel.set_legend(draft_legend(result.counts))
                    self._view_legend("拔模分析", draft_legend(result.counts))
                else:
                    result = an.undercut_analysis(shape, direction, self._meshes)
                    self.display.show_classes(self._meshes, result.classes, UNDERCUT_COLORS, "undercut")
                    panel.set_legend(undercut_legend(result.counts))
                    self._view_legend("底切分析", undercut_legend(result.counts))
                panel.result.setText(result.summary())
                self.last_result = result
            elif mode == "curvature":
                kind = str(panel.kind.currentData())  # type: ignore[union-attr]
                fields = an.curvature_fields(shape, kind)
                m = curvature_range(fields)
                self.display.show_field(fields, curvature_colors(), (-m, m), f"{kind} 1/mm", "curvature")
                flat = all(not np.any(np.abs(f.values[np.isfinite(f.values)]) > 1e-9) for f in fields)
                panel.result.setText(
                    "所有的面都是平面，沒有曲率。" if flat else f"色階範圍 ±{m:.4g} 1/mm（紅＝凸、藍＝凹；以 95% 位的曲率為上限，約半徑 {1.0 / m:.4g} mm）"
                )
                self.last_result = fields
            elif mode == "zebra":
                if self._meshes is None or self._shown_shape is not shape:
                    self._meshes = an.analysis_meshes(shape)
                self.display.show_zebra(self._meshes, panel.stripes.value(), bool(panel.orientation.currentData()))  # type: ignore[union-attr]
                panel.result.setText("轉動視角，條紋會隨之移動；條紋在面與面之間不連續處代表曲面有折角。")
        except KernelError as exc:
            panel.result.setText(str(exc))
            self.display.clear()
        self._shown_shape = shape

    def run_thickness(self) -> None:
        panel = self.panel
        shape = self.controller.display_shape
        if panel is None or shape is None:
            return
        self._thickness = an.thickness_fields(shape)
        self._shown_shape = shape
        self._recolor_thickness()

    def _recolor_thickness(self) -> None:
        panel, fields = self.panel, self._thickness
        if panel is None or fields is None:
            return
        target = panel.target.value()  # type: ignore[union-attr]
        values = np.concatenate([f.values for f in fields]) if fields else np.zeros(0)
        finite = values[np.isfinite(values)]
        if len(finite) == 0:
            panel.result.setText("沒有可量測的壁厚（模型不是封閉的實體）。")
            return
        vmax = max(target * 3.0, min(float(finite.max()), target * 12.0))
        self.display.show_field(fields, thickness_colors(target, vmax), (0.0, vmax), "mm", "thickness")
        thin = an.thin_area_fraction(fields, target)
        panel.result.setText(
            f"最薄處約 {float(finite.min()):.3f} mm；{thin * 100:.1f}% 的取樣點低於目標厚度 {target:g} mm（紅色區域）。"
        )
        self.last_result = fields

    # -- 幾何檢查 ---------------------------------------------------------------------------------------

    def check_geometry(self) -> bool:
        shape = self.controller.display_shape
        status = self.window.statusBar()  # type: ignore[attr-defined]
        if shape is None:
            status.showMessage("沒有實體可檢查", 5000)
            return False
        result = check_geometry(shape)
        self.last_check = result
        if self.check_dialog is None:
            dialog = GeometryCheckDialog(self.window)
            dialog.item_chosen.connect(self._select_issue)
            dialog.recheck_requested.connect(self.check_geometry)
            dialog.dismissed.connect(self._check_dismissed)
            self.check_dialog = dialog
            place_near(dialog, self.viewport)
        self.check_dialog.show_result(result)
        self._check_shape = shape
        self.check_view.show(shape, result)  # Wave BE: the faulty faces and edges in red, with tags
        self.check_dialog.show()
        status.showMessage(result.summary(), 6000)
        return True

    def _select_issue(self, element: str, index: int) -> None:
        """Select the face or edge of a list entry so the viewport highlights it."""
        if element in ("face", "edge") and index >= 0:
            self.window.selection.set([Pick(element, index=index)])  # type: ignore[attr-defined]
            self.check_view.choose(element, index)

    def _check_dismissed(self) -> None:
        """The result list was closed: take the red faces and edges away."""
        self._check_shape = None
        self.check_view.clear()
