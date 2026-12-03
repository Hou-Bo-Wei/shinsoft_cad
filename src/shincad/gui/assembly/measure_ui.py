"""量測 in the assembly window: between components, faces / edges / vertices of any component, origins and planes."""

from __future__ import annotations

from PySide6.QtCore import QObject
from PySide6.QtGui import QAction

from shincad.gui.actions import make_action
from shincad.gui.measure_tool import AssemblyMeasureHost, MeasureTool


class AssemblyMeasure(QObject):
    """The command and the tool of one assembly window (the tool is created on first use)."""

    def __init__(self, window) -> None:  # type: ignore[no-untyped-def]
        super().__init__(window)
        self.window = window
        self._tool: MeasureTool | None = None
        self.measure_action: QAction = make_action(
            window, "量測", "measure",
            "量測零組件之間、零組件的面／邊／頂點與基準面的距離、長度、面積與角度，在圖形區顯示尺寸；點選即可加入或移除項目", self.start,
        )

    @property
    def tool(self) -> MeasureTool:
        if self._tool is None:
            self._tool = MeasureTool(self.window, AssemblyMeasureHost(self.window))
        return self._tool

    def start(self) -> None:
        self.tool.start()
