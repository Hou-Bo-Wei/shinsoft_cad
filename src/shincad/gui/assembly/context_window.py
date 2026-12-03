"""在組合件中編輯零件 (edit a part in context): a part window that sits in an assembly.

The part keeps its own window, FeatureManager and sketch editor; ``PartContext`` adds what makes it "in the
assembly": the other components drawn translucent around the part, their edges and vertices offered to the sketch as
外部參考 (``Part.asm_context``, read by ``external_env_for_part``), the references following the other components when
the assembly changes, and 「返回組合件」 which saves the part and tells the assembly to reload it.

Wave AQ: the two windows work as one view of the same thing -- they sit side by side, their cameras follow each other
(the part window looks at the part in the coordinates of the part, the assembly window at the world: the camera is
moved by the pose of the component), the assembly window shows the part's features under the component and every
rebuild of the part updates the assembly live (before anything is saved). The part is *not* embedded in the assembly
window's own viewport: that window and the part window are built on different documents, FeatureManagers and sketch
editors, and sharing one viewport between them would mean rewriting both.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import numpy as np
from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QCheckBox, QLabel, QPushButton

from shincad.assembly import ext_faces, ext_refs, nested
from shincad.assembly import poses as P
from shincad.assembly.in_context import AssemblyContext
from shincad.assembly.library import library
from shincad.gui import vtk_api as vtk
from shincad.gui.assembly.display import to_vtk_matrix
from shincad.gui.scene import to_polydata
from shincad.kernel.mesh import tessellate

if TYPE_CHECKING:
    from shincad.gui.assembly.am_ui import TopDownUi
    from shincad.gui.main_window import MainWindow

_logger = logging.getLogger("shincad.gui")

CONTEXT_COLOR = (0.55, 0.68, 0.85)
CONTEXT_OPACITY = 0.28
#: How long the part waits after a rebuild before the assembly follows (a burst of edits becomes one update).
LIVE_DELAY_MS = 150
CAMERA_POLL_MS = 80


def camera_state(camera) -> tuple[np.ndarray, np.ndarray, np.ndarray, float, bool]:  # type: ignore[no-untyped-def]
    return (
        np.array(camera.GetPosition()), np.array(camera.GetFocalPoint()), np.array(camera.GetViewUp()),
        float(camera.GetParallelScale()), bool(camera.GetParallelProjection()),
    )


def _same_view(a: tuple, b: tuple) -> bool:
    return (
        a[4] == b[4]
        and all(np.allclose(x, y, rtol=0.0, atol=1e-6) for x, y in zip(a[:3], b[:3]))
        and abs(a[3] - b[3]) < 1e-6
    )


def moved_view(state: tuple, matrix: np.ndarray) -> tuple:
    """The camera ``state`` seen through the rigid transform ``matrix`` (points move, directions only turn)."""
    rot, move = matrix[:3, :3], matrix[:3, 3]
    position, focal, up, scale, parallel = state
    return (rot @ position + move, rot @ focal + move, rot @ up, scale, parallel)


def apply_view(camera, state: tuple) -> None:  # type: ignore[no-untyped-def]
    position, focal, up, scale, parallel = state
    camera.SetPosition(*[float(c) for c in position])
    camera.SetFocalPoint(*[float(c) for c in focal])
    camera.SetViewUp(*[float(c) for c in up])
    camera.SetParallelProjection(parallel)
    camera.SetParallelScale(scale)


class PartContext(QObject):
    """One part window editing component ``owner_id`` of an assembly document."""

    def __init__(self, window: "MainWindow", assembly_document: object, owner_id: str, ui: "TopDownUi") -> None:
        super().__init__(window)
        self.window = window
        self.owner_id = owner_id
        self.ui = ui
        self.context = AssemblyContext(assembly_document, owner_id)
        self._actors: list[vtk.vtkActor] = []
        part = window.controller.part
        if part is not None:
            part.asm_context = self.context  # read by the sketch editor's reference picker
        self.name_label = QLabel(f"在組合件中編輯：{self.context.owner_name()}")
        self.refs_label = QLabel("")
        self.sync_check = QCheckBox("同步視角")
        self.sync_check.setToolTip("組合件視窗與這個零件視窗的視角互相跟隨")
        self.sync_check.setChecked(True)
        self.arrange_button = QPushButton("並排")
        self.arrange_button.setToolTip("把組合件視窗與零件視窗並排在同一個螢幕上")
        self.return_button = QPushButton("返回組合件")
        self.return_button.setToolTip("儲存零件並回到組合件（組合件會重新讀取這個零件）")
        self.return_button.clicked.connect(self.return_to_assembly)
        self.arrange_button.clicked.connect(self.arrange_side_by_side)
        status = window.statusBar()
        status.addPermanentWidget(self.name_label)
        status.addPermanentWidget(self.refs_label)
        status.addPermanentWidget(self.sync_check)
        status.addPermanentWidget(self.arrange_button)
        status.addPermanentWidget(self.return_button)
        window.controller.state_changed.connect(self._retitle)
        window.controller.changed.connect(self._part_changed)
        window.destroyed.connect(lambda *_: self._finish())
        window.installEventFilter(self)  # a closed part window ends the in-context editing (also when it was not saved)
        self._finished = False
        self.live_updates = 0
        self._live_timer = QTimer(self)
        self._live_timer.setSingleShot(True)
        self._live_timer.setInterval(LIVE_DELAY_MS)
        self._live_timer.timeout.connect(self.live_update)
        self._camera_timer = QTimer(self)
        self._camera_timer.setInterval(CAMERA_POLL_MS)
        self._camera_timer.timeout.connect(self.sync_cameras)
        self._last_views: tuple[tuple, tuple] | None = None
        self._retitle()
        self.draw_others()
        self.update_label()
        self.publish_features()
        self._camera_timer.start()

    # -- the part window ---------------------------------------------------------------------------------

    def _retitle(self) -> None:
        self.window.setWindowTitle(f"{self.window.controller.window_title()}（在組合件「{self.context.owner_name()}」中）")

    def update_label(self) -> None:
        part = self.window.controller.part
        count = len(ext_refs.list_part_refs(part)) + len(ext_faces.list_face_refs(part)) if part is not None else 0
        self.refs_label.setText(f"外部參考：{count}")

    def eventFilter(self, obj, event) -> bool:  # type: ignore[no-untyped-def]
        if obj is self.window and event.type() == QEvent.Type.Hide:
            QTimer.singleShot(0, self._maybe_closed)
        return False

    def _maybe_closed(self) -> None:
        try:
            gone = not self.window.isVisible() and not self.window.isMinimized()
        except RuntimeError:  # already deleted
            gone = True
        if gone:
            self._finish()

    def _finish(self) -> None:
        """The part window is closed: stop following, give the assembly back its saved part and its colours."""
        if self._finished:
            return
        self._finished = True
        try:
            self._camera_timer.stop()
            self._live_timer.stop()
        except RuntimeError:
            pass
        self.ui.context_closed(self.owner_id)

    # -- the two windows as one view (Wave AQ) -----------------------------------------------------------------

    def arrange_side_by_side(self) -> None:
        """Assembly window on the left half of its screen, the part window on the right half."""
        assembly_window = self.ui.window
        screen = assembly_window.screen().availableGeometry()
        half = screen.width() // 2
        if assembly_window.isMaximized() or assembly_window.isFullScreen():
            assembly_window.showNormal()
        assembly_window.setGeometry(screen.x(), screen.y(), half, screen.height())
        if self.window.isMaximized():
            self.window.showNormal()
        self.window.setGeometry(screen.x() + half, screen.y(), screen.width() - half, screen.height())

    def _part_camera(self):  # type: ignore[no-untyped-def]
        return self.window.viewport.scene.renderer.GetActiveCamera()

    def _assembly_camera(self):  # type: ignore[no-untyped-def]
        return self.ui.window.viewport.scene.renderer.GetActiveCamera()

    def _to_part(self) -> np.ndarray | None:
        pose = nested.world_pose(self.context.assembly, self.owner_id)
        return None if pose is None else P.inverse(pose)

    def sync_cameras(self, force_from: str | None = None) -> str | None:
        """Make the two cameras look at the same thing; the one that moved since the last call is followed.
        Returns which camera was copied from (``"assembly"`` / ``"part"``), None when nothing had to change."""
        if not self.sync_check.isChecked():
            self._last_views = None
            return None
        to_part = self._to_part()
        if to_part is None:
            return None
        asm_cam, part_cam = self._assembly_camera(), self._part_camera()
        asm_view, part_view = camera_state(asm_cam), camera_state(part_cam)
        expected_part = moved_view(asm_view, to_part)
        if _same_view(expected_part, part_view) and force_from is None:
            self._last_views = (asm_view, part_view)
            return None
        source = force_from
        if source is None:
            last = self._last_views
            if last is None:
                source = "assembly"  # first time: the part follows the assembly
            elif not _same_view(last[0], asm_view):
                source = "assembly"
            elif not _same_view(last[1], part_view):
                source = "part"
            else:
                source = "assembly"
        if source == "assembly":
            apply_view(part_cam, expected_part)
            self.window.viewport.scene.renderer.ResetCameraClippingRange()
            self.window.viewport.render()
        else:
            apply_view(asm_cam, moved_view(part_view, P.inverse(to_part)))
            self.ui.window.viewport.scene.renderer.ResetCameraClippingRange()
            self.ui.window.viewport.render()
        self._last_views = (camera_state(asm_cam), camera_state(part_cam))
        return source

    def _part_changed(self) -> None:
        self.publish_features()
        self._live_timer.start()

    def publish_features(self) -> None:
        """Show the part's features under its component in the assembly's FeatureManager."""
        part = self.window.controller.part
        if part is None:
            return
        items = [(f.id, f.name, getattr(part.statuses.get(f.id), "state", "ok")) for f in part.features]
        try:
            self.ui.window.tree.set_editing(self.owner_id, items)
        except RuntimeError:  # the assembly window is gone
            pass

    def live_update(self) -> bool:
        """The part was rebuilt: the assembly shows and solves with the part as it is now (nothing saved yet)."""
        part = self.window.controller.part
        record = self.ui.window.controller.assembly.component(self.owner_id)
        if part is None or part.shape is None or record.config:
            return False
        if not library.set_live(record.part_path, part.shape):
            return False
        document = self.ui.window.controller.document
        document.rebuild_all()
        document.notify()
        self.live_updates += 1
        return True

    # -- the other components ----------------------------------------------------------------------------

    def draw_others(self) -> None:
        """Draw the other components translucent, in this part's coordinates (not picked, not part of the model)."""
        self.clear_others()
        renderer = self.window.viewport.scene.renderer
        for _cid, _name, shape, rel in self.context.others():
            try:
                vertices, triangles = tessellate(shape, 0.2, 0.2)
                poly = to_polydata(vertices, triangles)
                mapper = vtk.vtkPolyDataMapper()
                mapper.SetInputData(poly)
                mapper.SetResolveCoincidentTopologyToPolygonOffset()
                actor = vtk.vtkActor()
                actor.SetMapper(mapper)
                props = actor.GetProperty()
                props.SetColor(*CONTEXT_COLOR)
                props.SetOpacity(CONTEXT_OPACITY)
                props.EdgeVisibilityOn()
                props.SetEdgeColor(0.25, 0.3, 0.4)
                actor.SetUserMatrix(to_vtk_matrix(rel))
                actor.SetPickable(False)
                renderer.AddActor(actor)
                self._actors.append(actor)
            except Exception:  # noqa: BLE001  (one component that cannot be drawn must not stop the editing)
                _logger.exception("could not draw a component around the part")
        self.window.viewport.render()

    def clear_others(self) -> None:
        renderer = self.window.viewport.scene.renderer
        for actor in self._actors:
            renderer.RemoveActor(actor)
        self._actors.clear()

    @property
    def drawn(self) -> int:
        return len(self._actors)

    # -- following the assembly ------------------------------------------------------------------------------

    def assembly_changed(self) -> list[ext_refs.RefChange]:
        """The assembly was edited: redraw the other components and move the references that followed them."""
        self.context.invalidate()
        self.draw_others()
        changes: list[ext_refs.RefChange] = []
        controller = self.window.controller
        part = controller.part
        if part is not None and not controller.locked and getattr(self.window.sketch_editor, "ws", None) is None:
            try:
                changes = self.context.update_sources(controller.session, part.id)
            except Exception as exc:  # noqa: BLE001
                _logger.exception("could not follow the assembly")
                self.window.statusBar().showMessage(f"外部參考更新失敗：{exc}", 6000)
        moved = [c for c in changes if c.state in ("moved", "broken")]
        if moved:
            self.window.statusBar().showMessage(f"外部參考已更新（{len(moved)} 個）", 5000)
        self.update_label()
        return changes

    def update_references(self) -> list[ext_refs.RefChange]:
        """Follow now (also while a sketch is open: the sketch ends first)."""
        part = self.window.controller.part
        if part is None:
            return []
        changes = self.context.update_sources(self.window.controller.session, part.id)
        self.update_label()
        return changes

    # -- leaving ---------------------------------------------------------------------------------------------

    def return_to_assembly(self) -> bool:
        """返回組合件: save the part, close its window, and let the assembly reload the file."""
        window = self.window
        if not window.sketch_editor.request_close():
            return False
        if window.controller.is_dirty and not window.file_ui.save():
            return False
        part = window.controller.part
        if part is not None:
            part.asm_context = None
        self.clear_others()
        path = window.controller.path
        if path is not None:
            library.invalidate(path)
        self._finish()
        window.close()
        assembly_window = self.ui.window
        assembly_window.rebuild()
        assembly_window.raise_()
        return True
