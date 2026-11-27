"""評估 tab: 量測 (picked faces, edges, vertices) and 質量屬性 (volume, surface area, center of mass)."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMainWindow, QMessageBox

from shincad.gui.actions import make_action
from shincad.kernel import measure
from shincad.kernel.errors import KernelError


def _show_dialog(window: QMainWindow, title: str, text: str) -> None:
    box = QMessageBox(QMessageBox.Icon.NoIcon, title, text, QMessageBox.StandardButton.Ok, window)
    box.exec()
    box.deleteLater()


class EvaluateTools(QObject):
    """The two evaluation commands of the command manager."""

    def __init__(self, window: QMainWindow) -> None:
        super().__init__(window)
        self.window = window
        #: Replaceable for tests: ``(title, text)``.
        self.show_result: Callable[[str, str], None] = lambda title, text: _show_dialog(window, title, text)
        self.measure_action: QAction = make_action(
            window, "量測", "measure",
            "選取一或兩個面、邊或頂點後量測長度、面積、半徑、最短距離與角度", self.measure,
        )
        self.mass_properties_action: QAction = make_action(
            window, "質量屬性", "mass_props", "計算實體的體積、表面積與質心", self.mass_properties
        )

    def _picked_shapes(self) -> list:
        controller = self.window.controller  # type: ignore[attr-defined]
        shape = controller.display_shape
        if shape is None:
            return []
        faces, edges, vertices = shape.Faces(), shape.Edges(), shape.Vertices()
        pools = {"face": faces, "edge": edges, "vertex": vertices}
        found = []
        for pick in self.window.selection.items():  # type: ignore[attr-defined]
            pool = pools.get(pick.kind)
            if pool is not None and 0 <= pick.index < len(pool):
                found.append(pool[pick.index])
        return found

    def measure(self) -> bool:
        """量測 the selected items; the result goes to the dialog and the status bar."""
        status = self.window.statusBar()  # type: ignore[attr-defined]
        shapes = self._picked_shapes()
        try:
            result = measure.measure(shapes)
        except KernelError as exc:
            status.showMessage(str(exc), 6000)
            return False
        self.last_text = result.text()
        status.showMessage("量測：" + "，".join(f"{label} {value}" for label, value in result.lines[:2]), 8000)
        self.show_result("量測", self.last_text)
        return True

    def mass_properties(self) -> bool:
        """質量屬性 of the part's solid."""
        status = self.window.statusBar()  # type: ignore[attr-defined]
        part = self.window.controller.part  # type: ignore[attr-defined]
        if part is None or part.shape is None:
            status.showMessage("沒有實體可計算質量屬性", 6000)
            return False
        try:
            props = measure.mass_properties(part.shape)
        except KernelError as exc:
            status.showMessage(str(exc), 6000)
            return False
        cx, cy, cz = props.center
        self.last_text = (
            f"體積：{props.volume:.3f} mm³\n表面積：{props.area:.3f} mm²\n"
            f"質心：X {cx:.3f}  Y {cy:.3f}  Z {cz:.3f} mm"
        )
        self.show_result("質量屬性", self.last_text)
        return True
