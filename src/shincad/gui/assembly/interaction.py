"""Mouse and keyboard interaction of the assembly window that SolidWorks users expect (Wave BC).

* 插入零組件: the part follows the cursor as a translucent ghost; a click drops it, Esc cancels.
* The 結合 preview: when two entities are in the box the moving component glides to where the mate puts it.
* Right-click on a component in the view shows the FeatureManager's component menu.
* Commands that need a selection ("armed" commands) wait for it when it is not there yet, so the user may click the
  command first and the entities after.
* Esc cancels the open form, Enter confirms it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QCursor, QKeySequence, QShortcut
from PySide6.QtWidgets import QAbstractSpinBox, QApplication, QLineEdit, QMenu

from shincad.assembly import nested
from shincad.gui.assembly.placement import InsertPlacement
from shincad.gui.assembly.pose_animation import PoseAnimator, moving_ids
from shincad.gui.assembly.tree import KIND_COMPONENT
from shincad.gui.selection import Pick

if TYPE_CHECKING:  # pragma: no cover
    from shincad.gui.assembly.window import AssemblyWindow

_logger = logging.getLogger("shincad.gui")

_COMPONENT_PICKS = ("component", "face", "edge", "vertex")


@dataclass
class Armed:
    """A command that is waiting for the user to pick what it works on."""

    prompt: str
    ready: Callable[[], bool]
    action: Callable[[], object]


class AssemblyInteraction(QObject):
    def __init__(self, window: "AssemblyWindow") -> None:
        super().__init__(window)
        self.window = window
        self.placement = InsertPlacement(window.viewport, window.picker.scene.face_point_of)
        self.animator = PoseAnimator(window.display, self)
        self.animator.finished.connect(self._glide_done)
        #: The path of the part being placed (None: nothing is being placed).
        self.placing: str | None = None
        self.armed: Armed | None = None
        #: Replaceable for tests (the real one blocks): ``(menu, global position)``.
        self.exec_menu: Callable[[QMenu, object], object] = lambda menu, pos: menu.exec(pos)
        picker = window.picker
        picker.hover_override = self._hover
        picker.on_context_pick = self._context_clicked
        picker.on_escape.append(self.escape)
        window.selection.changed.connect(self._selection_changed)
        # the 3D view takes plain key presses for itself, so Enter needs shortcuts to reach the form / the placement
        self.enter_shortcuts = []
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            shortcut = QShortcut(QKeySequence(key), window.viewport)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda: self.key_press(Qt.Key.Key_Return))
            self.enter_shortcuts.append(shortcut)

    # -- 插入零組件 ------------------------------------------------------------------------------------------

    def begin_insert(self, path: str) -> bool:
        window = self.window
        self.disarm()
        window.picker.set_hover(None)
        if not self.placement.begin(path):  # the part cannot be read: the insert command says why
            return window.controller.execute("component_insert", {"path": path}).ok
        self.placing = path
        window.statusBar().showMessage("移動滑鼠到想放的位置，按一下放置零組件（Esc 取消；Enter 放在預設位置）")
        return True

    def _hover(self, x: float, y_top: float) -> bool:
        return self.placing is not None and self.placement.on_move(x, y_top)

    def click(self, x: float, y_top: float) -> bool:
        """A click while a part is being placed drops it where the ghost is."""
        if self.placing is None:
            return False
        position = self.placement.position_at(x, y_top)
        self.finish_placement(position)
        return True

    def finish_placement(self, position: list[float] | None) -> bool:
        """Drop the pending part at ``position`` (None: the default spot beside the others)."""
        path, self.placing = self.placing, None
        self.placement.end()
        if path is None:
            return False
        params: dict = {"path": path}
        if position is not None:
            params["position"] = position
        ok = self.window.controller.execute("component_insert", params).ok
        self.window.statusBar().showMessage("已插入零組件" if ok else "插入失敗", 4000)
        return ok

    def cancel_placement(self) -> None:
        if self.placing is not None:
            self.placing = None
            self.placement.end()
            self.window.statusBar().showMessage("已取消插入", 3000)

    # -- the mate preview -----------------------------------------------------------------------------------

    def preview(self, poses: object) -> None:
        """Show the poses of the mate being made (``None``: back to where the components really are).

        The components that move glide there (about 0.3 s, eased); the ones the mate does not move stay put.
        Which one moves is the solver's choice: components that are fixed never move, and of two floating ones the
        one the other mates hold less (or, when both are free, the one that has to travel less) gives way.
        """
        window = self.window
        assembly = window.controller.assembly
        target = nested.stored_poses(assembly) if poses is None else poses
        current = window.display.poses()
        if not moving_ids(current, target):  # type: ignore[arg-type]
            self.animator.stop()
            window.display.set_poses({**current, **target})  # type: ignore[arg-type]
            return
        if poses is None and window.mate_panel.mode == "idle":
            self.animator.stop()  # the form closed: the refresh that follows draws the real poses
            window.display.set_poses(target)  # type: ignore[arg-type]
            return
        window.picker.hide_highlights()
        self.animator.animate(target)  # type: ignore[arg-type]

    def _glide_done(self) -> None:
        """The components arrived: what can be clicked and what is highlighted follows them."""
        self.window._refresh_picking()  # noqa: SLF001

    @property
    def gliding(self) -> bool:
        return self.animator.running

    # -- right-click in the view ----------------------------------------------------------------------------

    @staticmethod
    def component_of(pick: Pick | None) -> str | None:
        if pick is None or pick.kind not in _COMPONENT_PICKS or not pick.key:
            return None
        return nested.top_id(pick.key)

    def component_menu(self, component_id: str) -> QMenu | None:
        """The very menu the FeatureManager tree shows for the component (one builder for both)."""
        return self.window.tree.build_menu(KIND_COMPONENT, component_id)

    def view_menu(self, pick: Pick | None) -> QMenu | None:
        component_id = self.component_of(pick)
        if component_id is None:
            return None
        try:
            self.window.controller.assembly.component(component_id)
        except KeyError:
            return None
        return self.component_menu(component_id)

    def _context_clicked(self, pick: Pick | None, _x: float, _y: float) -> None:
        window = self.window
        if self.placing is not None or window._busy_forms() or window.controller.locked:  # noqa: SLF001
            return
        menu = self.view_menu(pick)
        if menu is None:
            return
        component_id = self.component_of(pick)
        assert component_id is not None
        window.selection.set([Pick("component", key=component_id)])  # highlighted while the menu is open
        self.exec_menu(menu, QCursor.pos())
        menu.deleteLater()

    # -- commands that wait for their selection ---------------------------------------------------------------

    def arm(self, prompt: str, ready: Callable[[], bool], action: Callable[[], object]) -> None:
        """Wait for ``ready()`` to become true as the user picks, then run ``action`` (Esc cancels).

        A plain click adds to the selection meanwhile, so no Ctrl is needed to pick two things."""
        window = self.window
        self.armed = Armed(prompt, ready, action)
        window.picker.additive = True
        window.picker.keep_on_empty_click = True
        window.statusBar().showMessage(prompt + "（Esc 取消）")

    def disarm(self) -> bool:
        if self.armed is None:
            return False
        self.armed = None
        if not self.window._busy_forms():  # noqa: SLF001
            self.window.picker.additive = False
            self.window.picker.keep_on_empty_click = False
        return True

    def _selection_changed(self) -> None:
        armed = self.armed
        if armed is None:
            return
        if self.window._busy_forms():  # noqa: SLF001
            self.disarm()
            return
        try:
            ready = armed.ready()
        except Exception:  # noqa: BLE001
            _logger.exception("an armed command could not read the selection")
            ready = False
        if ready:
            self.disarm()
            armed.action()

    # -- keys ---------------------------------------------------------------------------------------------------

    def escape(self) -> bool:
        """Esc: cancel the placement, the armed command or the open form (in that order). True when it did something."""
        window = self.window
        if self.placing is not None:
            self.cancel_placement()
            return True
        if self.disarm():
            window.statusBar().showMessage("已取消", 3000)
            return True
        if window._busy_forms():  # noqa: SLF001
            window._corner_cancel()  # noqa: SLF001
            return True
        return False

    def key_press(self, key: int) -> bool:
        """Enter / Esc reaching the window itself (the viewport does not take keys). True when handled."""
        window = self.window
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self.placing is not None:
                self.finish_placement(None)
                return True
            focus = QApplication.focusWidget()
            if isinstance(focus, (QAbstractSpinBox, QLineEdit)):
                return False  # Enter there applies the typed value
            if window._busy_forms():  # noqa: SLF001
                window._corner_confirm()  # noqa: SLF001
                return True
            return False
        if key == Qt.Key.Key_Escape:
            return self.escape()
        return False

