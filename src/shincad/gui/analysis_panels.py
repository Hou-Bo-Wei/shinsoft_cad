"""Panels of the 評估 colour analyses (拔模、底切、曲率、斑馬紋、厚度) and of 幾何檢查."""

from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from shincad.gui.analysis_display import DRAFT_COLORS, UNDERCUT_COLORS
from shincad.kernel.analysis import CURVATURE_KINDS, DRAFT_CLASSES, UNDERCUT_CLASSES
from shincad.kernel.analysis_check import ISSUE_KINDS

#: Pull-direction choices: (text, direction) — None means "the selected face, plane or straight edge".
DIRECTIONS: tuple[tuple[str, tuple[float, float, float] | None], ...] = (
    ("上視基準面的法線（+Z）", (0.0, 0.0, 1.0)),
    ("前視基準面的法線（−Y）", (0.0, -1.0, 0.0)),
    ("右視基準面的法線（+X）", (1.0, 0.0, 0.0)),
    ("所選的面、基準面或直線邊", None),
)
MODES = {
    "draft": ("拔模分析", "依脫模方向把面分成正拔模、負拔模、需要拔模與跨立面。"),
    "undercut": ("底切分析", "找出沿脫模方向兩側開模都碰不到的面（底切）。"),
    "curvature": ("曲率", "以顏色顯示曲面的曲率：紅＝凸、藍＝凹、灰＝平。"),
    "zebra": ("斑馬紋", "以反射條紋檢視曲面連續性；轉動視角時條紋跟著移動。"),
    "thickness": ("厚度分析", "沿法線向內量測壁厚；低於目標厚度的區域以紅色顯示。"),
}


class AnalysisPanel(QDialog):
    """Small non-modal panel of one analysis: its options, a result text and 關閉 (which removes the colours)."""

    #: The options changed (the tools recompute).
    changed = Signal()
    #: 分析 was pressed (thickness: the computation is slow, so it is not automatic).
    run_requested = Signal()
    #: The panel was closed (the tools remove the colours then).
    closed = Signal()

    def __init__(self, mode: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        title, hint = MODES[mode]
        self.mode = mode
        self.setObjectName(f"analysis_panel_{mode}")
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowType.Tool, True)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(hint))
        form = QFormLayout()
        layout.addLayout(form)
        self.direction = self.reverse = self.angle = self.kind = self.stripes = self.orientation = self.target = None
        if mode in ("draft", "undercut"):
            self.direction = QComboBox()
            self.direction.setObjectName("analysis_direction")
            for text, value in DIRECTIONS:
                self.direction.addItem(text, value)
            form.addRow("脫模方向", self.direction)
            self.reverse = QCheckBox("反轉方向")
            self.reverse.setObjectName("analysis_reverse")
            form.addRow(self.reverse)
        if mode == "draft":
            self.angle = QDoubleSpinBox()
            self.angle.setObjectName("analysis_angle")
            self.angle.setRange(0.0, 89.0)
            self.angle.setDecimals(2)
            self.angle.setValue(1.0)
            self.angle.setSuffix("°")
            form.addRow("拔模角度", self.angle)
        if mode == "curvature":
            self.kind = QComboBox()
            self.kind.setObjectName("analysis_kind")
            for key, text in CURVATURE_KINDS.items():
                self.kind.addItem(text, key)
            form.addRow("曲率種類", self.kind)
        if mode == "zebra":
            self.stripes = QDoubleSpinBox()
            self.stripes.setObjectName("analysis_stripes")
            self.stripes.setRange(2.0, 60.0)
            self.stripes.setDecimals(0)
            self.stripes.setValue(12.0)
            form.addRow("條紋密度", self.stripes)
            self.orientation = QComboBox()
            self.orientation.setObjectName("analysis_orientation")
            self.orientation.addItem("垂直條紋", True)
            self.orientation.addItem("水平條紋", False)
            form.addRow("條紋方向", self.orientation)
        if mode == "thickness":
            self.target = QDoubleSpinBox()
            self.target.setObjectName("analysis_target")
            self.target.setRange(0.001, 1e5)
            self.target.setDecimals(3)
            self.target.setValue(2.0)
            self.target.setSuffix(" mm")
            form.addRow("目標厚度", self.target)
            self.run_button = QPushButton("分析")
            self.run_button.setObjectName("analysis_run")
            self.run_button.clicked.connect(self.run_requested)
            form.addRow(self.run_button)
        self.legend = QVBoxLayout()
        layout.addLayout(self.legend)
        self.result = QLabel("")
        self.result.setObjectName("analysis_result")
        self.result.setWordWrap(True)
        layout.addWidget(self.result)
        row = QHBoxLayout()
        row.addStretch(1)
        close = QPushButton("關閉")
        close.setObjectName("analysis_close")
        close.clicked.connect(self.close)
        row.addWidget(close)
        layout.addLayout(row)
        for widget in (self.direction, self.kind, self.orientation):
            if widget is not None:
                widget.currentIndexChanged.connect(lambda _: self.changed.emit())
        for widget in (self.reverse,):
            if widget is not None:
                widget.toggled.connect(lambda _: self.changed.emit())
        for widget in (self.angle, self.stripes):
            if widget is not None:
                widget.valueChanged.connect(lambda _: self.changed.emit())
        if self.target is not None:
            self.target.valueChanged.connect(lambda _: self.changed.emit())

    # -- options ------------------------------------------------------------------------------------

    def direction_choice(self) -> tuple[float, float, float] | None:
        """The pull direction the combo stands for (None: take it from the selection); reversed when asked."""
        if self.direction is None:
            return None
        value = self.direction.currentData()
        if value is not None and self.reverse is not None and self.reverse.isChecked():
            return (-value[0], -value[1], -value[2])
        return value

    def set_legend(self, entries: list[tuple[str, tuple[float, float, float], int]]) -> None:
        """Colour swatches with their text and counts."""
        _clear_layout(self.legend)
        for text, color, count in entries:
            row = QHBoxLayout()
            swatch = QFrame()
            swatch.setFixedSize(18, 14)
            swatch.setStyleSheet(
                "background-color: %s; border: 1px solid #555;" % QColor.fromRgbF(*color).name()
            )
            label = QLabel(f"{text}：{count} 個面")
            label.setObjectName("analysis_legend_entry")
            row.addWidget(swatch)
            row.addWidget(label, 1)
            self.legend.addLayout(row)

    def legend_texts(self) -> list[str]:
        texts = []
        for i in range(self.legend.count()):
            layout = self.legend.itemAt(i).layout()
            if layout is not None and layout.count() > 1 and layout.itemAt(1).widget() is not None:
                texts.append(layout.itemAt(1).widget().text())
        return texts

    def closeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        super().closeEvent(event)
        self.closed.emit()


def _clear_layout(layout) -> None:  # type: ignore[no-untyped-def]
    """Remove every widget and nested layout (the widgets are detached at once so none lingers on screen)."""
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
        elif item.layout() is not None:
            _clear_layout(item.layout())


def draft_legend(counts: dict[str, int]) -> list[tuple[str, tuple[float, float, float], int]]:
    return [(DRAFT_CLASSES[k], DRAFT_COLORS[k], counts.get(k, 0)) for k in DRAFT_CLASSES]


def undercut_legend(counts: dict[str, int]) -> list[tuple[str, tuple[float, float, float], int]]:
    return [(UNDERCUT_CLASSES[k], UNDERCUT_COLORS[k], counts.get(k, 0)) for k in UNDERCUT_CLASSES]


# -- 幾何檢查 ----------------------------------------------------------------------------------------------


class GeometryCheckDialog(QDialog):
    """Result list of 幾何檢查: choosing an entry selects the face or edge in the model."""

    #: (element, index) of the entry chosen in the list.
    item_chosen = Signal(str, int)
    recheck_requested = Signal()
    #: The dialog went away (closed or hidden): what it showed in the view has to go too.
    dismissed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("geometry_check_dialog")
        self.setWindowTitle("幾何檢查")
        self.setWindowFlag(Qt.WindowType.Tool, True)
        layout = QVBoxLayout(self)
        self.summary = QLabel("")
        self.summary.setObjectName("check_summary")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.filter = QComboBox()
        self.filter.setObjectName("check_filter")
        self.filter.addItem("全部問題", "")
        for key, text in ISSUE_KINDS.items():
            self.filter.addItem(text, key)
        layout.addWidget(self.filter)
        self.list = QListWidget()
        self.list.setObjectName("check_list")
        self.list.setMinimumWidth(360)
        self.list.setMinimumHeight(180)
        layout.addWidget(self.list)
        row = QHBoxLayout()
        again = QPushButton("重新檢查")
        again.setObjectName("check_again")
        again.clicked.connect(self.recheck_requested)
        close = QPushButton("關閉")
        close.setObjectName("check_close")
        close.clicked.connect(self.close)
        row.addWidget(again)
        row.addStretch(1)
        row.addWidget(close)
        layout.addLayout(row)
        self._issues: list = []
        self.list.currentRowChanged.connect(self._row_changed)
        self.filter.currentIndexChanged.connect(lambda _: self._fill())

    def show_result(self, result) -> None:  # type: ignore[no-untyped-def]
        self._issues = list(result.issues)
        self.summary.setText(result.summary())
        self._fill()

    def _fill(self) -> None:
        wanted = self.filter.currentData()
        self.list.blockSignals(True)
        self.list.clear()
        for issue in self._issues:
            if wanted and issue.kind != wanted:
                continue
            item = QListWidgetItem(f"{ISSUE_KINDS.get(issue.kind, issue.kind)}：{issue.message}")
            item.setData(Qt.ItemDataRole.UserRole, (issue.element, issue.index))
            self.list.addItem(item)
        self.list.blockSignals(False)

    def _row_changed(self, row: int) -> None:
        item = self.list.item(row)
        if item is None:
            return
        element, index = item.data(Qt.ItemDataRole.UserRole)
        self.item_chosen.emit(element, index)

    def texts(self) -> list[str]:
        return [self.list.item(i).text() for i in range(self.list.count())]

    def hideEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        super().hideEvent(event)
        self.dismissed.emit()


def place_near(widget: QWidget, anchor: QWidget, dx: int = 12, dy: int = 48) -> None:
    """Move a tool panel to the top-left corner of ``anchor`` (the graphics area)."""
    try:
        widget.move(anchor.mapToGlobal(QPoint(dx, dy)))
    except RuntimeError:
        pass
