"""Actions and menus of the view: 放大至適當大小, 局部放大, 上一個視角, 視角方位, 顯示樣式, 隱藏/顯示項目.

They are shared by the Heads-up View toolbar and the 檢視 menu, so the same ``QAction`` shows up in
both and keeps one checked state.
"""

from __future__ import annotations

from PySide6.QtCore import QObject
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import QMainWindow, QMenu

from shincad.gui.actions import make_action
from shincad.gui.camera import STANDARD_VIEWS, VIEW_LABELS
from shincad.gui.scene import DISPLAY_STYLES
from shincad.kernel import references as refs
from shincad.sketch.plane import SketchPlane

#: 隱藏/顯示項目: (datum token of ``datum_visibility_set``, menu text, icon).
VISIBILITY_ITEMS = (
    ("top", "上視基準面", "plane_top"),
    ("front", "前視基準面", "plane_front"),
    ("right", "右視基準面", "plane_right"),
    ("origin", "檢視原點", "origin"),
    ("axes", "檢視基準軸", "ref_axis"),
    ("reference", "檢視參考幾何", "ref_plane"),
    ("sketches", "檢視草圖", "sketch"),
)
PLANE_TOKENS = ("top", "front", "right")

# Ctrl+N shortcuts for the seven standard views, in table order.
VIEW_SHORTCUTS = {
    "front": "Ctrl+1",
    "back": "Ctrl+2",
    "left": "Ctrl+3",
    "right": "Ctrl+4",
    "top": "Ctrl+5",
    "bottom": "Ctrl+6",
    "iso": "Ctrl+7",
}
STYLE_ICONS = {
    "shaded_edges": "style_shaded_edges",
    "shaded": "style_shaded",
    "hidden_removed": "style_hidden_removed",
    "hidden_visible": "style_hidden_visible",
    "wireframe": "style_wireframe",
}


class ViewActions(QObject):
    """Builds and owns the view actions of a main window."""

    def __init__(self, window: QMainWindow) -> None:
        super().__init__(window)
        self.window = window
        self.viewport = window.viewport  # type: ignore[attr-defined]
        self.fit_action = make_action(
            window, "放大至適當大小", "fit_all", "讓模型填滿視窗", window._fit_all, ["F"]  # type: ignore[attr-defined]
        )
        self.box_zoom_action = make_action(
            window, "局部放大", "zoom_box", "在圖面上拖曳出一個方框，放大到該範圍", self.begin_box_zoom
        )
        self.previous_view_action = make_action(
            window, "上一個視角", "previous_view", "回到上一個視角", self.previous_view, ["Shift+Left"]
        )
        self.normal_to_action = make_action(
            window, "正視於", "normal_to", "把視角轉成正對選取的平面或基準面", self.normal_to, ["Ctrl+8"]
        )
        self.standard_view_actions: dict[str, QAction] = {}
        self.orientation_menu = QMenu("視角方位", window)
        for name in STANDARD_VIEWS:
            action = make_action(
                window, VIEW_LABELS[name], "iso_view" if name == "iso" else "view_orientation",
                f"切換到{VIEW_LABELS[name]}", lambda checked=False, n=name: self.viewport.set_view(n),
                [VIEW_SHORTCUTS[name]],
            )
            self.standard_view_actions[name] = action
            self.orientation_menu.addAction(action)
        self.orientation_menu.addSeparator()
        self.orientation_menu.addAction(self.normal_to_action)

        self.style_actions: dict[str, QAction] = {}
        self.style_menu = QMenu("顯示樣式", window)
        group = QActionGroup(window)
        group.setExclusive(True)
        for style, text in DISPLAY_STYLES.items():
            action = make_action(
                window, text, STYLE_ICONS[style], f"以「{text}」顯示模型",
                lambda checked=False, s=style: self.set_display_style(s), checkable=True,
            )
            action.setChecked(style == "shaded_edges")
            group.addAction(action)
            self.style_actions[style] = action
            self.style_menu.addAction(action)

        # What is shown is document state (saved with the file, not undoable): the actions run
        # ``datum_visibility_set`` and follow ``controller.view_changed``.
        self.visibility_menu = QMenu("隱藏/顯示項目", window)
        self.visibility_actions: dict[str, QAction] = {}
        self.all_planes_action = make_action(
            window, "檢視基準面", "plane_front", "顯示或隱藏上視、前視、右視基準面",
            lambda checked=False: self.set_planes_visible(self.all_planes_action.isChecked()), checkable=True,
        )
        self.all_planes_action.setChecked(True)
        self.visibility_menu.addAction(self.all_planes_action)
        for token, label, icon_name in VISIBILITY_ITEMS:
            action = make_action(
                window, label, icon_name, "", lambda checked=False, t=token: self._toggled(t), checkable=True
            )
            action.setChecked(True)
            self.visibility_actions[token] = action
            if token in PLANE_TOKENS:
                action.setText("　" + label)
            self.visibility_menu.addAction(action)
            if token == "right":
                self.visibility_menu.addSeparator()
        self.visibility_menu.addSeparator()
        window.controller.view_changed.connect(self.sync_visibility)  # type: ignore[attr-defined]

    def add_relations_action(self, sketch_action: QAction, apply) -> QAction:  # type: ignore[no-untyped-def]
        """檢視草圖限制條件: a twin of the sketch editor's toggle (``apply`` redraws), listed with the view items.

        Both stay in step; the twin is only usable while a sketch is being edited.
        """
        window = self.window
        action = make_action(
            window, "檢視草圖限制條件", "show_relations", "顯示或隱藏草圖裡的限制條件圖示（編輯草圖時可用）", checkable=True
        )
        action.setChecked(sketch_action.isChecked())
        action.setEnabled(sketch_action.isEnabled())

        def from_view(flag: bool) -> None:
            if sketch_action.isChecked() != flag:
                sketch_action.setChecked(flag)
                apply()

        action.toggled.connect(from_view)
        sketch_action.toggled.connect(action.setChecked)
        sketch_action.changed.connect(lambda: action.setEnabled(sketch_action.isEnabled()))
        self.visibility_menu.addAction(action)
        self.relations_view_action = action
        return action

    # -- standard views and the rest ---------------------------------------------------------------

    def set_display_style(self, style: str) -> None:
        self.viewport.set_display_style(style)
        self.style_actions[style].setChecked(True)

    def previous_view(self) -> None:
        if not self.viewport.previous_view():
            self.window.statusBar().showMessage("沒有上一個視角", 3000)  # type: ignore[attr-defined]

    def begin_box_zoom(self) -> None:
        self.viewport.begin_box_zoom()
        self.window.statusBar().showMessage("局部放大：在圖面上拖曳出要放大的範圍", 6000)  # type: ignore[attr-defined]

    def normal_frame(self) -> "refs.PlaneFrame | None":
        """Frame of the selected planar face or plane (None when nothing suitable is selected)."""
        window = self.window
        editor = window.sketch_editor  # type: ignore[attr-defined]
        if editor.ws is not None:
            plane = editor.ws.sketch.plane
            return refs.PlaneFrame(tuple(plane.origin), tuple(plane.x_dir), tuple(plane.y_dir))  # type: ignore[arg-type]
        selection = window.selection  # type: ignore[attr-defined]
        controller = window.controller  # type: ignore[attr-defined]
        face = selection.first("face")
        if face is not None and controller.display_shape is not None:
            try:
                return refs.face_plane_frame(controller.display_shape, face.index)
            except refs.StaleReferenceError:
                return None
        datum = selection.first("datum_plane")
        if datum is not None:
            plane = SketchPlane.named(datum.key)
            return refs.PlaneFrame(tuple(plane.origin), tuple(plane.x_dir), tuple(plane.y_dir))  # type: ignore[arg-type]
        ref_plane = selection.first("ref_plane")
        part = controller.part
        if ref_plane is not None and part is not None:
            data = part.resolved.get(ref_plane.key)
            if data is not None and data.get("kind") == "plane":
                return refs.PlaneFrame(tuple(data["origin"]), tuple(data["x_dir"]), tuple(data["y_dir"]))  # type: ignore[arg-type]
        return None

    def normal_to(self) -> bool:
        """正視於: look straight at the selected plane."""
        frame = self.normal_frame()
        if frame is None:
            self.window.statusBar().showMessage("請先選取一個平面、基準面或模型的平面", 5000)  # type: ignore[attr-defined]
            return False
        x, y = frame.x_dir, frame.y_dir
        normal = (
            x[1] * y[2] - x[2] * y[1],
            x[2] * y[0] - x[0] * y[2],
            x[0] * y[1] - x[1] * y[0],
        )
        self.viewport.view_normal_to(normal, tuple(y))
        return True

    # -- hide / show --------------------------------------------------------------------------------

    def _toggled(self, token: str) -> None:
        self.window.set_item_visible(token, self.visibility_actions[token].isChecked())  # type: ignore[attr-defined]

    def set_planes_visible(self, visible: bool) -> None:
        for token in PLANE_TOKENS:
            self.window.set_item_visible(token, visible)  # type: ignore[attr-defined]

    def sync_visibility(self) -> None:
        document = self.window.controller.document  # type: ignore[attr-defined]
        for token, action in self.visibility_actions.items():
            action.setChecked(not document.is_hidden(token))
        self.all_planes_action.setChecked(all(not document.is_hidden(t) for t in PLANE_TOKENS))
