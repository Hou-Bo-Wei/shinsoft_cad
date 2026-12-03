"""在組合件中編輯零件 (edit a part in context): a part window that sits in an assembly.

The part keeps its own window, FeatureManager and sketch editor; ``PartContext`` adds what makes it "in the
assembly": the other components drawn translucent around the part, their edges and vertices offered to the sketch as
外部參考 (``Part.asm_context``, read by ``external_env_for_part``), the references following the other components when
the assembly changes, and 「返回組合件」 which saves the part and tells the assembly to reload it.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QLabel, QPushButton

from shincad.assembly import ext_refs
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
        self.return_button = QPushButton("返回組合件")
        self.return_button.setToolTip("儲存零件並回到組合件（組合件會重新讀取這個零件）")
        self.return_button.clicked.connect(self.return_to_assembly)
        status = window.statusBar()
        status.addPermanentWidget(self.name_label)
        status.addPermanentWidget(self.refs_label)
        status.addPermanentWidget(self.return_button)
        window.controller.state_changed.connect(self._retitle)
        window.destroyed.connect(lambda *_: self.ui.context_closed(self.owner_id))
        self._retitle()
        self.draw_others()
        self.update_label()

    # -- the part window ---------------------------------------------------------------------------------

    def _retitle(self) -> None:
        self.window.setWindowTitle(f"{self.window.controller.window_title()}（在組合件「{self.context.owner_name()}」中）")

    def update_label(self) -> None:
        part = self.window.controller.part
        count = len(ext_refs.list_part_refs(part)) if part is not None else 0
        self.refs_label.setText(f"外部參考：{count}")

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
        self.ui.context_closed(self.owner_id)
        window.close()
        assembly_window = self.ui.window
        assembly_window.rebuild()
        assembly_window.raise_()
        return True
