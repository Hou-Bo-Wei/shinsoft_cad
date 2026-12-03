"""剖面視角 panel and actions, shared by the part window and the assembly window."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
from PySide6.QtCore import QObject, QPoint, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from shincad.gui.actions import make_action
from shincad.gui.analysis_section import SectionView
from shincad.kernel.analysis_section import MAX_SECTION_PLANES, STANDARD_NAMES, SectionPlane

SELECTED_KEY = "selected"
SELECTED_TEXT = "所選的平面或面"
_DEFAULT_REFERENCES = ("front", "top", "right")


class PlaneGroup(QGroupBox):
    """The controls of one section plane (SolidWorks' 剖面 1/2/3)."""

    edited = Signal(object)  # self

    def __init__(self, number: int, reference: str, frame_available: bool, parent: QWidget | None = None) -> None:
        super().__init__(f"剖面 {number}", parent)
        self.number = number
        self.setObjectName(f"section_group_{number}")
        self.setCheckable(True)
        self.setChecked(False)
        self._frame: tuple[tuple, tuple, tuple] | None = None  # (origin, x_dir, y_dir) of a picked plane
        form = QFormLayout(self)
        self.reference = QComboBox()
        self.reference.setObjectName(f"section_reference_{number}")
        for key, text in STANDARD_NAMES.items():
            self.reference.addItem(text, key)
        if frame_available:
            self.reference.addItem(SELECTED_TEXT, SELECTED_KEY)
        self.reference.setCurrentIndex(max(0, self.reference.findData(reference)))
        form.addRow("參考剖面", self.reference)
        self.offset = QDoubleSpinBox()
        self.offset.setObjectName(f"section_offset_{number}")
        self.offset.setRange(-1e6, 1e6)
        self.offset.setDecimals(3)
        self.offset.setSingleStep(1.0)
        self.offset.setSuffix(" mm")
        form.addRow("偏移距離", self.offset)
        self.rotation_x = QDoubleSpinBox()
        self.rotation_x.setObjectName(f"section_rotation_x_{number}")
        self.rotation_y = QDoubleSpinBox()
        self.rotation_y.setObjectName(f"section_rotation_y_{number}")
        for spin, label in ((self.rotation_x, "繞 X 旋轉"), (self.rotation_y, "繞 Y 旋轉")):
            spin.setRange(-180.0, 180.0)
            spin.setDecimals(2)
            spin.setSuffix("°")
            form.addRow(label, spin)
        self.flip = QCheckBox("反轉剖面方向")
        self.flip.setObjectName(f"section_flip_{number}")
        form.addRow(self.flip)
        self.toggled.connect(lambda _: self.edited.emit(self))
        self.reference.currentIndexChanged.connect(lambda _: self.edited.emit(self))
        for spin in (self.offset, self.rotation_x, self.rotation_y):
            spin.valueChanged.connect(lambda _: self.edited.emit(self))
        self.flip.toggled.connect(lambda _: self.edited.emit(self))

    def picked_frame(self):  # type: ignore[no-untyped-def]
        return self._frame

    def set_frame(self, frame: tuple[tuple, tuple, tuple] | None) -> None:
        self._frame = frame

    def plane(self) -> SectionPlane | None:
        """The plane the controls describe (None when the group is off or the picked reference is gone)."""
        if not self.isChecked():
            return None
        key = self.reference.currentData()
        kwargs = dict(
            offset=self.offset.value(), rotation_x=self.rotation_x.value(), rotation_y=self.rotation_y.value(),
            flip=self.flip.isChecked(),
        )
        if key == SELECTED_KEY:
            if self._frame is None:
                return None
            origin, x_dir, y_dir = self._frame
            return SectionPlane(tuple(origin), tuple(x_dir), tuple(y_dir), name="selected", **kwargs)  # type: ignore[arg-type]
        return SectionPlane.standard(str(key), **kwargs)

    def load(self, plane: SectionPlane) -> None:
        widgets = (self, self.reference, self.offset, self.rotation_x, self.rotation_y, self.flip)
        for w in widgets:
            w.blockSignals(True)
        self.setChecked(True)
        if plane.name in STANDARD_NAMES:
            self.reference.setCurrentIndex(self.reference.findData(plane.name))
        else:
            self._frame = (plane.origin, plane.x_dir, plane.y_dir)
            index = self.reference.findData(SELECTED_KEY)
            if index >= 0:
                self.reference.setCurrentIndex(index)
        self.offset.setValue(plane.offset)
        self.rotation_x.setValue(plane.rotation_x)
        self.rotation_y.setValue(plane.rotation_y)
        self.flip.setChecked(plane.flip)
        for w in widgets:
            w.blockSignals(False)


class SectionPanel(QDialog):
    """Non-modal 剖面視角 PropertyManager: up to three planes, 顯示封蓋, 確定 keeps the section, 取消 undoes it."""

    def __init__(self, tools: "SectionTools", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tools = tools
        self.view = tools.view
        self.setObjectName("section_panel")
        self.setWindowTitle("剖面視角")
        self.setWindowFlag(Qt.WindowType.Tool, True)
        self._before = self.view.snapshot()
        self._active_group: PlaneGroup | None = None
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("以最多三個剖面切開模型檢視內部；不會更動模型。\n拖曳圖面上的箭頭可移動剖面。"))
        frame_available = tools.frame_provider is not None
        self.groups = [
            PlaneGroup(i + 1, _DEFAULT_REFERENCES[i], frame_available, self) for i in range(MAX_SECTION_PLANES)
        ]
        for group in self.groups:
            layout.addWidget(group)
            group.edited.connect(self._edited)
        self.caps_check = QCheckBox("顯示剖面封蓋")
        self.caps_check.setObjectName("section_caps")
        self.caps_check.setChecked(self.view.caps_enabled)
        self.caps_check.toggled.connect(lambda _: self._apply())
        layout.addWidget(self.caps_check)
        row = QHBoxLayout()
        row.addStretch(1)
        self.ok_button = QPushButton("確定")
        self.ok_button.setObjectName("section_ok")
        self.cancel_button = QPushButton("取消")
        self.cancel_button.setObjectName("section_cancel")
        self.ok_button.clicked.connect(self.accept)
        self.cancel_button.clicked.connect(self.reject)
        row.addWidget(self.ok_button)
        row.addWidget(self.cancel_button)
        layout.addLayout(row)
        self._loading = True
        for group, plane in zip(self.groups, self.view.planes):
            group.load(plane)
        self._loading = False
        if not self.view.planes:  # a fresh section: plane 1 through the middle of the model
            self.groups[0].setChecked(True)
            self.groups[0].offset.setValue(tools.centre_offset(self.groups[0].plane()))
        self._active_group = next((g for g in self.groups if g.isChecked()), None)
        self.view.on_handle_offset = self._handle_moved
        self._apply()

    # -- groups to planes ------------------------------------------------------------------------

    def _enabled(self) -> list[PlaneGroup]:
        return [g for g in self.groups if g.plane() is not None]

    def _edited(self, group: PlaneGroup) -> None:
        if self._loading:
            return
        if group.reference.currentData() == SELECTED_KEY:
            frame = tools_frame(self.tools)
            if frame is not None:
                group.set_frame(frame)
            elif group.picked_frame() is None:
                self.tools.window.statusBar().showMessage("請先選取一個平面、基準面或模型的平面，再選「所選的平面或面」", 6000)
        if group.isChecked():
            self._active_group = group
            if group.offset.value() == 0.0 and not group.property("centred"):
                group.setProperty("centred", True)  # a plane switched on for the first time goes through the middle
                group.offset.blockSignals(True)
                group.offset.setValue(self.tools.centre_offset(group.plane()))
                group.offset.blockSignals(False)
        self._apply()

    def _apply(self) -> None:
        if self._loading:
            return
        enabled = self._enabled()
        if len(enabled) == 0 and self.view.active:
            self.view.clear()
            self.tools.sync_action()
            return
        self.view.set_planes([g.plane() for g in enabled], caps=self.caps_check.isChecked())  # type: ignore[misc]
        self.tools.sync_action()
        self._show_handle()

    def _show_handle(self) -> None:
        enabled = self._enabled()
        if self._active_group in enabled:
            self.view.handle.show_for(enabled.index(self._active_group))  # type: ignore[arg-type]
        elif enabled:
            self._active_group = enabled[0]
            self.view.handle.show_for(0)
        else:
            self.view.handle.hide()

    def _handle_moved(self, index: int, offset: float) -> None:
        enabled = self._enabled()
        if 0 <= index < len(enabled):
            spin = enabled[index].offset
            spin.blockSignals(True)
            spin.setValue(offset)
            spin.blockSignals(False)

    # -- finishing -------------------------------------------------------------------------------

    def done(self, result: int) -> None:
        self.view.handle.hide()
        self.view.on_handle_offset = None
        if result == QDialog.DialogCode.Rejected:
            self.view.restore(self._before)
            self.tools.sync_action()
        self.tools.panel = None
        super().done(result)


def tools_frame(tools: "SectionTools"):  # type: ignore[no-untyped-def]
    """(origin, x_dir, y_dir) of the plane or face selected now, or None."""
    if tools.frame_provider is None:
        return None
    frame = tools.frame_provider()
    return None if frame is None else (frame.origin, frame.x_dir, frame.y_dir)


class SectionTools(QObject):
    """The 剖面視角 action (checkable: on = a section is shown) and its panel for one window."""

    def __init__(self, window, viewport, frame_provider: Callable[[], object] | None = None) -> None:  # type: ignore[no-untyped-def]
        super().__init__(window)
        self.window = window
        self.viewport = viewport
        self.frame_provider = frame_provider
        self.view = SectionView(viewport)
        viewport.section_view = self.view
        self.panel: SectionPanel | None = None
        self.action: QAction = make_action(
            window, "剖面視角", "section_cut", "用最多三個剖面切開模型檢視內部（再按一次關閉）", self._toggled, checkable=True
        )
        self.edit_action: QAction = make_action(
            window, "編輯剖面視角…", "section_cut", "開啟剖面視角面板，調整剖面位置、旋轉與封蓋", self.open_panel
        )

    def sync_action(self) -> None:
        self.action.blockSignals(True)
        self.action.setChecked(self.view.active)
        self.action.blockSignals(False)
        self.edit_action.setEnabled(True)

    def _toggled(self, checked: bool) -> None:
        if checked:
            self.open_panel()
        else:
            self.close_panel()
            self.view.clear()
            self.sync_action()

    def open_panel(self) -> None:
        if self.panel is not None:
            self.panel.raise_()
            return
        panel = SectionPanel(self, self.window)
        self.panel = panel
        try:
            top_left = self.viewport.mapToGlobal(QPoint(12, 48))
            panel.move(top_left)
        except RuntimeError:  # the viewport is not shown yet (a test): leave the placement to the window system
            pass
        panel.show()
        self.sync_action()

    def close_panel(self) -> None:
        panel = self.panel
        if panel is None:
            return
        panel.accept()

    def centre_offset(self, plane: SectionPlane | None) -> float:
        """The offset that puts ``plane`` through the middle of the model (0 when nothing is drawn)."""
        bounds = self.view.model_bounds()
        if bounds is None or plane is None:
            return 0.0
        centre = np.array([(bounds[0] + bounds[1]) / 2, (bounds[2] + bounds[3]) / 2, (bounds[4] + bounds[5]) / 2])
        return float(np.dot(centre - np.asarray(plane.origin), plane.base_normal()))
