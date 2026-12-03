"""Double-click and right-click on things in the graphics area and the tree.

SolidWorks: double-clicking a feature (in the tree or one of its faces) shows its dimensions;
right-clicking a sketch offers 編輯草圖, right-clicking a feature offers 編輯特徵, and a plane
offers 草圖 and 正視於 (the context toolbar).
"""

from __future__ import annotations

from PySide6.QtCore import QObject
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QMainWindow, QMenu

from shincad.core.pattern_features import feature_for_face
from shincad.gui.dimension_overlay import DimensionOverlay
from shincad.gui.icons import icon
from shincad.gui.selection import Pick

PLANE_KINDS = ("datum_plane", "ref_plane")


class GraphicsContext(QObject):
    """Wires the picker's double-click / right-click and the tree's double-click to dimensions and menus."""

    def __init__(self, window: QMainWindow) -> None:
        super().__init__(window)
        self.window = window
        self.overlay = DimensionOverlay(window)
        #: Replaceable for tests (the real one blocks): ``(menu, global position)``.
        self.exec_menu = lambda menu, pos: menu.exec(pos)
        window.picker.on_double_pick = self.double_clicked  # type: ignore[attr-defined]
        window.picker.on_context_pick = self.right_clicked  # type: ignore[attr-defined]
        window.picker.on_clear.append(self.overlay.hide)  # type: ignore[attr-defined]
        window.feature_tree.dimensions_requested.connect(self.show_dimensions)  # type: ignore[attr-defined]
        window.sketch_editor.mode_changed.connect(lambda active: active and self.overlay.hide())  # type: ignore[attr-defined]
        window.property_panel.mode_changed.connect(self._form_changed)  # type: ignore[attr-defined]

    def _form_changed(self) -> None:
        if self.window.property_panel.mode != "idle":  # type: ignore[attr-defined]
            self.overlay.hide()

    # -- what a pick belongs to --------------------------------------------------------------------

    def feature_of(self, pick: Pick | None) -> str | None:
        """Id of the feature a pick belongs to (a face: the feature that made it)."""
        if pick is None:
            return None
        if pick.kind in ("sketch", "feature", "ref_plane", "ref_axis"):
            return pick.key
        controller = self.window.controller  # type: ignore[attr-defined]
        part = controller.part
        if pick.kind == "face" and part is not None and controller.display_shape is not None:
            try:
                return feature_for_face(part, pick.index, controller.display_shape)
            except Exception:  # noqa: BLE001  (an unknown owner simply has no dimensions)
                return None
        return None

    # -- double click --------------------------------------------------------------------------------

    def show_dimensions(self, feature_id: str) -> int:
        """Select the feature in the tree and show its dimensions."""
        tree = self.window.feature_tree  # type: ignore[attr-defined]
        if tree.selected_feature_id() != feature_id:
            tree.select_feature(feature_id)
        return self.overlay.show_for(feature_id)

    def double_clicked(self, pick: Pick | None) -> None:
        feature_id = self.feature_of(pick)
        if feature_id is None:
            self.overlay.hide()
        else:
            self.show_dimensions(feature_id)

    # -- right click ---------------------------------------------------------------------------------

    def build_menu(self, pick: Pick | None) -> QMenu | None:
        """Context menu for a pick (None when it has nothing to offer)."""
        window = self.window
        controller = window.controller  # type: ignore[attr-defined]
        part = controller.part
        menu = QMenu(window)
        feature_id = self.feature_of(pick)
        if feature_id is not None and part is not None:
            try:
                feature = part.find(feature_id)
            except KeyError:
                feature = None
            if feature is not None:
                if feature.type == "sketch":
                    menu.addAction(icon("edit_sketch"), "編輯草圖", lambda: window.sketch_editor.begin_edit(feature_id))  # type: ignore[attr-defined]
                else:
                    menu.addAction(icon("edit_feature"), "編輯特徵", lambda: window.edit_feature(feature_id))  # type: ignore[attr-defined]
                    owner = feature.params.get("sketch")
                    if isinstance(owner, str) and any(f.id == owner for f in part.features):
                        menu.addAction(
                            icon("edit_sketch"), "編輯草圖", lambda: window.sketch_editor.begin_edit(owner)  # type: ignore[attr-defined]
                        )
                menu.addAction(icon("dimension"), "顯示尺寸", lambda: self.show_dimensions(feature_id))
        if pick is not None and (pick.kind in PLANE_KINDS or self._is_plane_face(pick)):
            if menu.actions():
                menu.addSeparator()
            menu.addAction(icon("sketch"), "草圖", lambda: window.sketch_editor.begin_on_pick(pick))  # type: ignore[attr-defined]
            menu.addAction(icon("normal_to"), "正視於", window.view_actions.normal_to)  # type: ignore[attr-defined]
        appearance = getattr(window, "appearance", None)  # Wave AE: 右鍵 → 外觀 on a face or a body
        if appearance is not None:
            appearance.add_context_actions(menu, pick)
        return menu if menu.actions() else None

    def _is_plane_face(self, pick: Pick) -> bool:
        if pick.kind != "face":
            return False
        shape = self.window.controller.display_shape  # type: ignore[attr-defined]
        try:
            return shape is not None and shape.Faces()[pick.index].geomType() == "PLANE"
        except Exception:  # noqa: BLE001
            return False

    def right_clicked(self, pick: Pick | None) -> None:
        """Select what was clicked (SolidWorks does), then offer its menu."""
        picker = self.window.picker  # type: ignore[attr-defined]
        if pick is not None and pick not in self.window.selection:  # type: ignore[attr-defined]
            picker.click(pick)
        menu = self.build_menu(pick)
        if menu is not None:
            self.exec_menu(menu, QCursor.pos())
            menu.deleteLater()
