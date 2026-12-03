"""Sheet-metal forming tools in 3D (wave AR): click placement with a live preview, a rotation handle and the dialog of
the custom forming tool (成形工具 made from a part).

While a ``forming_tool`` form is open a left click on a planar face of the sheet sets the form's face and position (the
panel's live preview shows the pressed tool right away); a ring with a knob around the position turns the tool about the
face normal when dragged (the form's 旋轉角度 follows). Nothing here edits the document: every change goes through the
form, so 確定 is one undo step like for any typed value.
"""

from __future__ import annotations

import math
import time
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
)

from shincad.gui import vtk_api as vtk
from shincad.gui.selection import Pick, reference_from_pick
from shincad.kernel import references as kernel_refs
from shincad.kernel import sheetmetal_forming as forming
from shincad.kernel.topology import list_faces

if TYPE_CHECKING:
    from shincad.gui.main_window import MainWindow

__all__ = ["CustomFormingDialog", "FormingPlacement", "angle_on_plane"]

Vec3 = tuple[float, float, float]

HANDLE_COLOR = (1.0, 0.55, 0.0)
HANDLE_HOT_COLOR = (1.0, 0.1, 0.1)
GRAB_PIXELS = 14.0
PREVIEW_INTERVAL = 0.15
#: Rotation snaps to this many degrees while the knob is dragged (hold nothing; type a value for finer angles).
SNAP_DEGREES = 1.0
_RING_POINTS = 72


def angle_on_plane(origin: Vec3, u: Vec3, v: Vec3, normal: Vec3, ray_a: Vec3, ray_b: Vec3) -> float | None:
    """Angle (degrees, from ``u`` toward ``v``) of the point where the ray ``a -> b`` meets the plane; None if parallel."""
    d = tuple(b - a for a, b in zip(ray_a, ray_b))
    denominator = sum(d[i] * normal[i] for i in range(3))
    if abs(denominator) < 1e-12:
        return None
    t = sum((origin[i] - ray_a[i]) * normal[i] for i in range(3)) / denominator
    point = tuple(ray_a[i] + t * d[i] - origin[i] for i in range(3))
    x = sum(point[i] * u[i] for i in range(3))
    y = sum(point[i] * v[i] for i in range(3))
    return math.degrees(math.atan2(y, x))


class FormingPlacement(QObject):
    """Click placement and the rotation handle of the open ``forming_tool`` form."""

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self._window = window
        self._panel = window.property_panel
        self._picker = window.picker
        self._viewport = window.viewport
        self._renderer = window.viewport.scene.renderer
        self._actors: list[vtk.vtkActor] = []
        self.frame: tuple | None = None  # (origin, u0, v0, normal) with u0 at rotation 0
        self.radius = 8.0
        self.rotation = 0.0
        self.dragging = False
        self._last_preview = 0.0
        self._installed = False
        self._panel.mode_changed.connect(self.refresh)
        self._panel.preview_changed.connect(self._after_preview)
        self._viewport.input_widget.installEventFilter(self)

    # -- state ----------------------------------------------------------------------------------

    @property
    def active(self) -> bool:
        return self._panel.mode != "idle" and self._panel.feature_type_name == "forming_tool"

    @property
    def visible(self) -> bool:
        return bool(self._actors)

    def _after_preview(self, _shape) -> None:  # type: ignore[no-untyped-def]
        if not self.dragging:
            self.refresh()

    def refresh(self) -> None:
        """Install or remove the click placer and (re)draw the rotation handle to match the open form."""
        if self.dragging:
            return
        if self.active:
            if self._picker.point_placer is None:
                self._picker.point_placer = self.place
                self._installed = True
        elif self._installed:
            if self._picker.point_placer == self.place:
                self._picker.point_placer = None
            self._installed = False
        self.frame = self._compute_frame() if self.active else None
        self._rebuild()

    def _shape_before(self):  # type: ignore[no-untyped-def]
        controller = self._window.controller
        part = controller.part
        if part is None:
            return None
        fid = self._panel.feature_id if self._panel.mode == "edit" else None
        return part.shape_before(fid) if fid else part.shape

    def _compute_frame(self):  # type: ignore[no-untyped-def]
        panel = self._panel
        shape = self._shape_before()
        if shape is None:
            return None
        try:
            ref = panel.reference_box("face").value()
            if not ref:
                return None
            index = kernel_refs.resolve_face_reference(shape, ref.get("selector"))
            position = panel.field_value("position")
            point = None if not position else tuple(float(c) for c in position)
            self.rotation = float(panel.field_value("rotation") or 0.0)
            origin, u0, v0, n, _face = forming.face_frame(shape, index, point, 0.0)
        except Exception:  # noqa: BLE001  (a stale reference, a curved face, a half-typed value: no handle)
            return None
        self.radius = self._tool_radius()
        return tuple(origin), tuple(u0), tuple(v0), tuple(n)

    def _tool_radius(self) -> float:
        sizes = []
        for key in ("length", "width", "diameter"):
            try:
                value = self._panel.field_value(key)
                if value is not None:
                    sizes.append(float(value))
            except (KeyError, TypeError, ValueError):
                pass
        return max(max(sizes, default=10.0) * 0.75, 6.0)

    # -- placing ---------------------------------------------------------------------------------

    def place(self, face_index: int, point: Vec3) -> bool:
        """A left click on face ``face_index`` at ``point``: the form takes the face and the position."""
        panel = self._panel
        shape = self._window.controller.display_shape
        if shape is None or not self.active:
            return False
        try:
            info = list_faces(shape)[face_index]
        except IndexError:
            return False
        if info.surface_type != "plane":
            panel.error_label.setText("成形工具只能放在平面上：請點選鈑金的平面")
            return False
        ref = reference_from_pick(Pick("face", face_index), shape)
        if ref is None:
            return False
        panel.reference_box("face").set_value(ref)
        panel.set_field("position", [round(float(c), 3) for c in point])
        panel.error_label.setText("")
        panel.refresh_preview()
        self.refresh()
        return True

    # -- the handle ------------------------------------------------------------------------------

    def knob(self) -> Vec3 | None:
        if self.frame is None:
            return None
        origin, u0, v0, _n = self.frame
        a = math.radians(self.rotation)
        return tuple(origin[i] + self.radius * (math.cos(a) * u0[i] + math.sin(a) * v0[i]) for i in range(3))  # type: ignore[return-value]

    def _remove(self) -> None:
        for actor in self._actors:
            self._renderer.RemoveActor(actor)
        had = bool(self._actors)
        self._actors = []
        if had:
            self._viewport.render()

    def _rebuild(self) -> None:
        self._remove()
        if self.frame is None:
            return
        origin, u0, v0, n = self.frame
        lift = tuple(n[i] * 0.05 * self.radius for i in range(3))
        centre = tuple(origin[i] + lift[i] for i in range(3))
        points = vtk.vtkPoints()
        lines = vtk.vtkCellArray()
        for k in range(_RING_POINTS):
            a = 2.0 * math.pi * k / _RING_POINTS
            points.InsertNextPoint(*(centre[i] + self.radius * (math.cos(a) * u0[i] + math.sin(a) * v0[i]) for i in range(3)))
        lines.InsertNextCell(_RING_POINTS + 1)
        for k in range(_RING_POINTS):
            lines.InsertCellPoint(k)
        lines.InsertCellPoint(0)
        knob = self.knob()
        assert knob is not None
        spoke_end = points.InsertNextPoint(*(knob[i] + lift[i] for i in range(3)))
        spoke_start = points.InsertNextPoint(*centre)
        lines.InsertNextCell(2)
        lines.InsertCellPoint(spoke_start)
        lines.InsertCellPoint(spoke_end)
        poly = vtk.vtkPolyData()
        poly.SetPoints(points)
        poly.SetLines(lines)
        self._actors.append(self._actor(poly, 2.5))
        sphere = vtk.vtkSphereSource()
        sphere.SetCenter(*(knob[i] + lift[i] for i in range(3)))
        sphere.SetRadius(max(self.radius * 0.1, 0.4))
        sphere.SetThetaResolution(16)
        sphere.SetPhiResolution(12)
        sphere.Update()
        self._actors.append(self._actor(sphere.GetOutput(), 1.0))
        self._viewport.render()

    def _actor(self, poly, width: float) -> vtk.vtkActor:  # type: ignore[no-untyped-def]
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(poly)
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        props = actor.GetProperty()
        props.SetColor(*(HANDLE_HOT_COLOR if self.dragging else HANDLE_COLOR))
        props.SetLighting(False)
        props.SetLineWidth(width)
        actor.SetUseBounds(0)
        actor.SetPickable(False)
        self._renderer.AddActor(actor)
        return actor

    # -- projection ------------------------------------------------------------------------------

    def _display(self, point: Vec3) -> tuple[float, float]:
        self._renderer.SetWorldPoint(point[0], point[1], point[2], 1.0)
        self._renderer.WorldToDisplay()
        x, y, _ = self._renderer.GetDisplayPoint()
        return x, y

    def _ray(self, x: float, y: float) -> tuple[Vec3, Vec3]:
        points = []
        for z in (0.0, 1.0):
            self._renderer.SetDisplayPoint(x, y, z)
            self._renderer.DisplayToWorld()
            w = self._renderer.GetWorldPoint()
            points.append((w[0] / w[3], w[1] / w[3], w[2] / w[3]))
        return points[0], points[1]

    def hit(self, x: float, y: float) -> bool:
        knob = self.knob()
        if knob is None:
            return False
        kx, ky = self._display(knob)
        return math.hypot(x - kx, y - ky) <= GRAB_PIXELS

    # -- dragging (device pixels, y up, like VTK) ------------------------------------------------

    def begin_drag(self, x: float, y: float) -> bool:
        if not self.visible or not self.hit(x, y):
            return False
        self.dragging = True
        self._rebuild()
        return True

    def drag_to(self, x: float, y: float, *, force_preview: bool = False) -> None:
        if not self.dragging or self.frame is None:
            return
        origin, u0, v0, n = self.frame
        a, b = self._ray(x, y)
        angle = angle_on_plane(origin, u0, v0, n, a, b)  # type: ignore[arg-type]
        if angle is None:
            return
        angle = round(angle / SNAP_DEGREES) * SNAP_DEGREES
        self.rotation = angle
        self._panel.set_field("rotation", angle)
        self._rebuild()
        now = time.monotonic()
        if force_preview or now - self._last_preview >= PREVIEW_INTERVAL:
            self._last_preview = now
            self._panel.refresh_preview()

    def end_drag(self) -> None:
        if not self.dragging:
            return
        self.dragging = False
        self._panel.refresh_preview()
        self.refresh()

    # -- Qt events -------------------------------------------------------------------------------

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # type: ignore[override]
        if obj is not self._viewport.input_widget or not self.visible or self._viewport.box_zoom_active:
            return False
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            x, y = self._viewport._device_point(event)
            return self.begin_drag(x, y)
        if kind == QEvent.Type.MouseMove:
            x, y = self._viewport._device_point(event)
            if self.dragging:
                self.drag_to(x, y)
                return True
            widget = self._viewport.input_widget
            if self.hit(x, y):
                widget.setCursor(Qt.CursorShape.PointingHandCursor)
            elif widget.cursor().shape() == Qt.CursorShape.PointingHandCursor:
                widget.unsetCursor()
            return False
        if kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton and self.dragging:
            x, y = self._viewport._device_point(event)
            self.drag_to(x, y, force_preview=True)
            self.end_drag()
            return True
        return False


class CustomFormingDialog(QDialog):
    """Pick the tool part, its locating sketch and the faces left open; 確定 runs ``forming_tool_from_part``."""

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self._window = window
        self.setWindowTitle("自訂成形工具")
        self.setObjectName("custom_forming_dialog")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("用文件裡另一個零件當成形工具：它的停止面站在定位草圖的平面上，往草圖法向長出去。"))
        form = QFormLayout()
        layout.addLayout(form)
        self.part_combo = QComboBox()
        self.part_combo.setObjectName("custom_forming_part")
        form.addRow("工具零件", self.part_combo)
        self.sketch_combo = QComboBox()
        self.sketch_combo.setObjectName("custom_forming_sketch")
        form.addRow("定位草圖", self.sketch_combo)
        layout.addWidget(QLabel("移除面（打勾的面保持開口，停止面一定開口）："))
        self.faces = QListWidget()
        self.faces.setObjectName("custom_forming_faces")
        layout.addWidget(self.faces)
        self.target_label = QLabel("")
        self.target_label.setObjectName("custom_forming_target")
        self.target_label.setWordWrap(True)
        layout.addWidget(self.target_label)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self._parts = []
        controller = window.controller
        for part in controller.document.parts:
            if part.id != controller.part_id and part.shape is not None and part.shape.Solids():
                self._parts.append(part)
                self.part_combo.addItem(part.name, part.id)
        self.part_combo.currentIndexChanged.connect(self._fill_source)
        self._fill_source()
        self._update_target()

    @property
    def source(self):  # type: ignore[no-untyped-def]
        index = self.part_combo.currentIndex()
        return self._parts[index] if 0 <= index < len(self._parts) else None

    def _fill_source(self) -> None:
        self.sketch_combo.clear()
        self.faces.clear()
        part = self.source
        if part is None:
            return
        self.sketch_combo.addItem("（不用：來源零件的上視基準面）", None)
        for feature in part.features:
            if feature.type == "sketch":
                self.sketch_combo.addItem(feature.name, feature.id)
        for info in list_faces(part.shape):
            normal = "" if info.normal is None else f"，朝向 ({info.normal[0]:.1f}, {info.normal[1]:.1f}, {info.normal[2]:.1f})"
            item = QListWidgetItem(f"面 {info.index}：{info.surface_type}{normal}，中心 z = {info.center[2]:.2f} mm")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            item.setData(Qt.ItemDataRole.UserRole, info.index)
            self.faces.addItem(item)

    def _update_target(self) -> None:
        pick = self._window.selection.first("face")
        shape = self._window.controller.display_shape
        ok = pick is not None and shape is not None and bool(self.source)
        self.target_label.setText("要壓的鈑金表面：3D 視窗中選取的面（位置在面中心，之後可在特徵表單調整）" if ok else "沒有選取鈑金平面或沒有工具零件")
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(ok)

    def params(self) -> dict | None:
        """The ``forming_tool_from_part`` parameters of the dialog (None while something is missing)."""
        controller = self._window.controller
        pick = self._window.selection.first("face")
        source = self.source
        if pick is None or source is None or controller.display_shape is None:
            return None
        ref = reference_from_pick(pick, controller.display_shape)
        if ref is None:
            return None
        params: dict = {"part_id": controller.part_id, "source_part_id": source.id, "face": ref}
        sketch = self.sketch_combo.currentData()
        if sketch:
            params["locating_sketch"] = sketch
        removed = [
            int(self.faces.item(row).data(Qt.ItemDataRole.UserRole))
            for row in range(self.faces.count())
            if self.faces.item(row).checkState() == Qt.CheckState.Checked
        ]
        if removed:
            params["remove_face_indices"] = removed
        return params


def run_custom_forming(window: "MainWindow") -> bool:
    """Open the dialog and add the custom forming tool; True when a feature was added."""
    if window.selection.first("face") is None:
        window.statusBar().showMessage("請先在 3D 視窗點選要壓成形的鈑金平面，再按自訂成形工具", 6000)
        return False
    dialog = CustomFormingDialog(window)
    if dialog.source is None:
        window.statusBar().showMessage("文件裡沒有其他零件可以當成形工具（先建立工具零件）", 6000)
        return False
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return False
    params = dialog.params()
    if params is None:
        return False
    result = window.controller.execute_checked("forming_tool_from_part", params)
    if not result.ok:
        window.statusBar().showMessage(result.message, 8000)
        return False
    return True


__all__ += ["run_custom_forming"]
