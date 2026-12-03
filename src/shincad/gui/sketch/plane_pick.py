"""草圖 with nothing selected: choose the sketch plane by clicking, like SolidWorks.

No modal dialog. The three standard planes appear in the 3D view and light up under the cursor, the
PropertyManager says what to do, and the next click on a planar model face, a plane in the 3D view or a
plane / reference plane in the FeatureManager tree starts the sketch there. Esc or the ✗ cancels.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMainWindow, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from shincad.gui.icons import icon
from shincad.gui.selection import Pick

PLANE_NAMES = ("top", "front", "right")
#: What a click may choose.
PLANE_KINDS = ("face", "datum_plane", "ref_plane")

HINT = "選擇一個基準面或平面以建立草圖"
DETAIL = (
    "• 在圖形區按一下模型的平面，或三個預設基準面（游標移上去會亮起）。\n"
    "• 也可以在左上角的特徵樹選基準面或參考基準面。\n"
    "• 按 Esc 或 ✗ 取消。"
)
NOT_PLANAR = "所選的面不是平面，無法在其上建立草圖；請選平面或基準面"
NOT_A_PLANE = "請選擇基準面或模型的平面來建立草圖"


class PlanePickPanel(QWidget):
    """The PropertyManager page of the plane-choosing state."""

    cancel_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        self.icon_label = QLabel()
        self.icon_label.setFixedSize(28, 28)
        self.icon_label.setScaledContents(True)
        self.icon_label.setPixmap(icon("sketch").pixmap(28, 28))
        header.addWidget(self.icon_label)
        title = QLabel("草圖")
        title.setStyleSheet("font-weight: bold;")
        title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        header.addWidget(title, 1)
        self.cancel_button = QToolButton()
        self.cancel_button.setIcon(icon("cancel"))
        self.cancel_button.setAutoRaise(True)
        self.cancel_button.setToolTip("取消")
        self.cancel_button.clicked.connect(self.cancel_requested)
        header.addWidget(self.cancel_button)
        layout.addLayout(header)
        self.hint_label = QLabel(HINT)
        self.hint_label.setWordWrap(True)
        self.hint_label.setStyleSheet("font-weight: bold;")
        layout.addWidget(self.hint_label)
        self.detail_label = QLabel(DETAIL)
        self.detail_label.setWordWrap(True)
        layout.addWidget(self.detail_label)
        layout.addStretch(1)


class PlanePicker(QObject):
    """The plane-choosing state of the 草圖 command (``active`` while it waits for the click)."""

    #: True when the state starts, False when it ends (a plane was chosen or it was cancelled).
    mode_changed = Signal(bool)

    def __init__(self, window: QMainWindow) -> None:
        super().__init__(window)
        self.window = window
        self.panel = PlanePickPanel()
        self.panel.cancel_requested.connect(self.cancel)
        self.active = False
        self._saved_group = True
        self._saved_planes: dict[str, bool] = {}
        self._escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), window)
        self._escape.setContext(Qt.ShortcutContext.WindowShortcut)
        self._escape.setEnabled(False)
        self._escape.activated.connect(self.cancel)
        window.selection.changed.connect(self._selection_changed)  # type: ignore[attr-defined]

    # -- entering and leaving ----------------------------------------------------------------------

    def begin(self, message: str | None = None, *, quiet: bool = False) -> bool:
        """Show the three planes and wait for the user to click one (or a planar face)."""
        window = self.window
        if self.active or window.sketch_editor.active:  # type: ignore[attr-defined]
            return False
        if window.controller.part is None:  # type: ignore[attr-defined]
            self._message("文件中沒有零件，無法建立草圖")
            return False
        datum = window.viewport.scene.datum  # type: ignore[attr-defined]
        self._saved_group = datum.is_visible("planes")
        self._saved_planes = {name: datum.is_plane_visible(name) for name in PLANE_NAMES}
        self.active = True
        window.selection.clear()  # type: ignore[attr-defined]
        for name in PLANE_NAMES:
            datum.set_plane_visible(name, True)
        window.viewport.set_datum_visible("planes", True)  # type: ignore[attr-defined]
        window.picker.set_plane_mode(True)  # type: ignore[attr-defined]
        self._escape.setEnabled(True)
        self.panel.hint_label.setText(HINT)
        self.mode_changed.emit(True)
        if not quiet:
            self._message(message or HINT)
        return True

    def _leave(self) -> None:
        """Back to the normal display; not an event of its own (callers emit ``mode_changed``)."""
        window = self.window
        self.active = False
        self._escape.setEnabled(False)
        window.picker.set_plane_mode(False)  # type: ignore[attr-defined]
        datum = window.viewport.scene.datum  # type: ignore[attr-defined]
        for name, shown in self._saved_planes.items():
            datum.set_plane_visible(name, shown)
        window.viewport.set_datum_visible("planes", self._saved_group)  # type: ignore[attr-defined]

    def cancel(self, announce: bool = True) -> bool:
        """Esc / ✗: leave the state without a sketch."""
        if not self.active:
            return False
        self._leave()
        self.mode_changed.emit(False)
        if announce:
            self._message("已取消草圖")
        return True

    # -- choosing ----------------------------------------------------------------------------------

    def _selection_changed(self) -> None:
        """A click in the 3D view or the tree changed the selection: the last item is the choice."""
        if not self.active:
            return
        items = self.window.selection.items()  # type: ignore[attr-defined]
        if items:
            self.choose(items[-1])

    def choose(self, pick: Pick) -> bool:
        """Start the sketch on ``pick``; a pick that is no plane is refused and the state goes on."""
        if not self.active:
            return False
        if pick.kind not in PLANE_KINDS:
            return self._refuse(NOT_A_PLANE)
        if pick.kind == "face" and not is_planar_face(self.window.controller.display_shape, pick.index):  # type: ignore[attr-defined]
            return self._refuse(NOT_PLANAR)
        self._leave()
        self.mode_changed.emit(False)
        if self.window.sketch_editor.begin_on_pick(pick):  # type: ignore[attr-defined]
            return True
        self.begin(quiet=True)  # the plane could not be used (the editor said why): keep waiting for another one
        return False

    def _refuse(self, text: str) -> bool:
        self._message(text)
        selection = self.window.selection  # type: ignore[attr-defined]
        selection.clear()
        return False

    def _message(self, text: str) -> None:
        self.window.statusBar().showMessage(text, 8000)  # type: ignore[attr-defined]


def is_planar_face(shape, index: int) -> bool:  # type: ignore[no-untyped-def]
    """True when face ``index`` of ``shape`` is a plane."""
    try:
        return shape is not None and shape.Faces()[index].geomType() == "PLANE"
    except Exception:  # noqa: BLE001
        return False


__all__ = ["PlanePicker", "PlanePickPanel", "is_planar_face", "HINT"]
