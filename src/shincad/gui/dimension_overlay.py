"""Shows a feature's dimensions over the graphics area (SolidWorks: double-click a feature).

Each number is a small label following its 3D anchor; double-clicking a label opens the
「修改」 box and stores the new value with ``feature_edit`` (the part rebuilds, the labels
refresh). The labels go away on Esc / a click on empty space, when a sketch or a form opens,
and when the document is replaced.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer, Signal
from PySide6.QtWidgets import QLabel, QMessageBox, QWidget

from shincad.gui.dimension_items import DimItem, feature_items, unit_spec
from shincad.gui.sketch.inline_edit import InlineValueBox

STACK_STEP_PX = 24


class DimLabel(QLabel):
    """One number; a double-click asks to change it."""

    activated = Signal(object)

    def __init__(self, item: DimItem, parent: QWidget) -> None:
        super().__init__(item.text, parent)
        self.item = item
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)  # above the OpenGL view
        self.setObjectName("featureDimension")
        self.setStyleSheet(
            "#featureDimension { background: #fffbe6; color: #1d3b66; border: 1px solid #c9a227;"
            " padding: 1px 5px; font-weight: bold; }"
        )
        self.setToolTip("雙擊修改這個數值")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.adjustSize()

    def mouseDoubleClickEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        self.activated.emit(self.item)
        event.accept()


class DimensionOverlay(QObject):
    """Owner of the dimension labels of the feature being shown."""

    #: Which feature's dimensions are shown (None: none).
    shown_changed = Signal(object)

    def __init__(self, window) -> None:  # type: ignore[no-untyped-def]
        super().__init__(window)
        self.window = window
        self.viewport = window.viewport
        self.controller = window.controller
        self.feature_id: str | None = None
        self.labels: list[DimLabel] = []
        #: Replaceable for tests: returns the new value or None, given ``(item, global_pos)``.
        self.ask_value: Callable[[DimItem, QPoint], float | None] = self._ask_value_inline
        #: Replaceable for tests: asks 此組態／所有組態 when the part has several configurations; returns
        #: ``"this"``, ``"all"`` or None (cancelled).
        self.ask_scope: Callable[[], str | None] = self._ask_scope_box
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self.reposition)
        self.viewport.scene.renderer.GetActiveCamera().AddObserver("ModifiedEvent", self._camera_changed)
        self.viewport.installEventFilter(self)
        self.controller.changed.connect(self._document_changed)
        self.controller.replaced.connect(self.hide)

    # -- showing ------------------------------------------------------------------------------------

    def show_for(self, feature_id: str) -> int:
        """Show the dimensions of ``feature_id``; returns how many labels there are."""
        self._clear()
        self.feature_id = feature_id
        for item in feature_items(self.controller, feature_id):
            label = DimLabel(item, self.viewport)
            label.activated.connect(self.edit)
            self.labels.append(label)
        self.reposition()
        for label in self.labels:
            label.show()
            label.raise_()
        self.shown_changed.emit(feature_id)
        if not self.labels:
            self.window.statusBar().showMessage("這個特徵沒有可顯示的尺寸", 4000)
        return len(self.labels)

    def hide(self) -> None:
        if self.feature_id is None and not self.labels:
            return
        self._clear()
        self.feature_id = None
        self.shown_changed.emit(None)

    def _clear(self) -> None:
        for label in self.labels:
            label.hide()
            label.setParent(None)
            label.deleteLater()
        self.labels = []

    def texts(self) -> list[str]:
        return [label.text() for label in self.labels]

    def label_for(self, key: str) -> DimLabel | None:
        return next((label for label in self.labels if label.item.key == key), None)

    # -- placement -------------------------------------------------------------------------------------

    def _camera_changed(self, *_args) -> None:  # type: ignore[no-untyped-def]
        if self.labels:
            self._timer.start()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # type: ignore[override]
        if obj is self.viewport and event.type() == QEvent.Type.Resize and self.labels:
            self._timer.start()
        return False

    def reposition(self) -> None:
        """Put every label next to the screen position of its 3D anchor."""
        renderer = self.viewport.scene.renderer
        widget = self.viewport.input_widget
        ratio = widget.devicePixelRatioF()
        height = widget.height()
        stacked: dict[tuple[int, int], int] = {}
        for label in self.labels:
            x, y, z = label.item.anchor
            renderer.SetWorldPoint(x, y, z, 1.0)
            renderer.WorldToDisplay()
            dx, dy, _ = renderer.GetDisplayPoint()
            px, py = int(dx / ratio), int(height - dy / ratio)
            slot = stacked.get((px // 12, py // 12), 0)
            stacked[(px // 12, py // 12)] = slot + 1
            label.move(px - label.width() // 2, py - label.height() // 2 + slot * STACK_STEP_PX)

    # -- reacting to the document -------------------------------------------------------------------------

    def _document_changed(self) -> None:
        if self.feature_id is None:
            return
        part = self.controller.part
        if part is None or not any(f.id == self.feature_id for f in part.features):
            self.hide()
            return
        self.show_for(self.feature_id)

    # -- changing a value ---------------------------------------------------------------------------------

    def _ask_value_inline(self, item: DimItem, global_pos: QPoint) -> float | None:
        box = InlineValueBox(unit_spec(item), True, self.window.sketch_editor._evaluate_number, self.window, unit=item.unit, units=self.window.sketch_editor._units())
        answer = box.exec_at(global_pos)
        box.deleteLater()
        return None if answer is None else float(answer if not isinstance(answer, tuple) else answer[0])

    def edit(self, item: DimItem) -> bool:
        """Ask for a new value of ``item`` and store it; True when the document changed."""
        label = next((lab for lab in self.labels if lab.item is item), None)
        where = label.mapToGlobal(QPoint(label.width() + 6, 0)) if label is not None else QPoint(0, 0)
        value = self.ask_value(item, where)
        if value is None:
            return False
        scope = self._scope()
        if scope is None:
            return False
        self.controller.edit_scope = scope  # type: ignore[attr-defined]  # read by dimension_items when it stores the value
        try:
            message = item.apply(value)
        finally:
            self.controller.edit_scope = "auto"  # type: ignore[attr-defined]
        if message:
            self.window.statusBar().showMessage(message, 8000)
            return False
        return True

    def _scope(self) -> str | None:
        """SolidWorks' 「修改」 question: this configuration or all of them (only asked when there are several)."""
        part = self.controller.part
        if part is None or not part.configs.multi:
            return "auto"
        return self.ask_scope()

    def _ask_scope_box(self) -> str | None:
        part = self.controller.part
        box = QMessageBox(self.window)
        box.setWindowTitle("修改尺寸")
        box.setText(f"這個尺寸要套用到哪裡？（目前組態：{part.configs.active}）")
        this_button = box.addButton("此組態", QMessageBox.ButtonRole.AcceptRole)
        all_button = box.addButton("所有組態", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(this_button)
        box.exec()
        clicked = box.clickedButton()
        box.deleteLater()
        return "this" if clicked is this_button else "all" if clicked is all_button else None
