"""Side panel of the sketch editor: solver status, the property fields of the
selected (or being drawn) entity, and the applicable constraints."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QSizePolicy,
    QToolButton,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shincad.core.units import ANGLE_UNITS, MMGS, DocUnits, parse_quantity
from shincad.gui.icons import icon
from shincad.gui.units_ui import display_text
from shincad.gui.sketch.tools import Option, Tool
from shincad.gui.sketch.relations import relation_label_for
from shincad.gui.sketch.workspace import relation_label
from shincad.sketch.model import Sketch

#: Columns of the spline table: (row key, header). Weight and angle are the tangent handle (切線控制點) of the point.
SPLINE_COLUMNS = (("x", "X"), ("y", "Y"), ("weight", "力度"), ("angle", "角度"))
#: Which columns of the spline table are lengths / angles (the weight has no unit).
SPLINE_KINDS = {"x": "length", "y": "length", "angle": "angle"}

HINT_NO_SELECTION = "選取圖元後，可在下方加入限制條件。按住 Ctrl 可連續選取多個（含模型邊線、頂點、其他草圖）。"

#: Property fields by form mode: (key, label, unit).
FORM_FIELDS = {
    "line": (("length", "長度", "mm"), ("angle", "角度", "度")),
    "drawing_line": (("length", "長度", "mm"), ("angle", "角度", "度")),
    "circle": (("radius", "半徑", "mm"),),
    "arc": (("radius", "半徑", "mm"),),
    "point": (("x", "X", "mm"), ("y", "Y", "mm")),
    "ellipse": (
        ("cx", "中心 X", "mm"), ("cy", "中心 Y", "mm"), ("major", "長軸半徑", "mm"), ("minor", "短軸半徑", "mm"),
        ("angle", "長軸角度", "度"),
    ),
}
#: Where the anchor point sits on a text.
TEXT_ALIGNS = (("left", "靠左（起點在左端）"), ("center", "置中"), ("right", "靠右（起點在右端）"))
#: Milliseconds after the last keystroke before the text content is applied.
TEXT_DELAY_MS = 400
FORM_TITLES = {
    "line": "直線",
    "drawing_line": "直線（繪製中，輸入後按 Enter 完成這一段）",
    "circle": "圓",
    "arc": "圓弧",
    "point": "點",
    "ellipse": "橢圓",
}


def _number_text(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".") if abs(value) >= 1e-9 else "0"


def _kind_of_unit(unit: str) -> str | None:
    """The quantity kind of a form field's unit text (``mm`` / ``度``)."""
    return {"mm": "length", "度": "angle"}.get(unit)


class SketchPanel(QWidget):
    """Shows the solver status, a PropertyManager-like form and a list of constraints."""

    #: A constraint type was chosen: (type name, entity ids in signature order).
    constraint_chosen = Signal(str, object)
    #: Enter pressed in a property field: (form mode, {key: value}, key of the edited field).
    property_entered = Signal(str, object, str)
    #: A tool setting was changed: (option key, new value).
    option_changed = Signal(str, object)
    #: A tool button was pressed: its key.
    action_invoked = Signal(str)
    #: A cell of the spline table was edited: (spline id, point index, column key, new value).
    spline_edited = Signal(str, int, str, float)
    #: The 封閉 box of the spline form was toggled: (spline id, closed).
    spline_closed_toggled = Signal(str, bool)
    #: A field of the text form was changed: (text id, key, new value).
    text_edited = Signal(str, str, object)
    #: A field of the block instance form was changed: (instance id, "angle" or "scale", new value).
    instance_edited = Signal(str, str, float)
    #: A button of the block instance form was pressed: (instance id, "edit" or "explode").
    instance_action = Signal(str, str)
    #: The ✓ / ✗ at the top of the property manager.
    confirm_requested = Signal()
    cancel_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        # PropertyManager header: icon, title and the ✓ / ✗ buttons.
        header = QHBoxLayout()
        self.icon_label = QLabel()
        self.icon_label.setFixedSize(28, 28)
        self.icon_label.setScaledContents(True)
        header.addWidget(self.icon_label)
        self.title_label_main = QLabel("草圖")
        self.title_label_main.setStyleSheet("font-weight: bold;")
        self.title_label_main.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        header.addWidget(self.title_label_main, 1)
        self.confirm_button = self._header_button("confirm", "確認（Ctrl+Enter）", self.confirm_requested)
        self.cancel_button = self._header_button("cancel", "取消", self.cancel_requested)
        header.addWidget(self.confirm_button)
        header.addWidget(self.cancel_button)
        layout.addLayout(header)
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.tool_box = QGroupBox("")
        tool_layout = QVBoxLayout(self.tool_box)
        self.prompt_label = QLabel("")
        self.prompt_label.setWordWrap(True)
        tool_layout.addWidget(self.prompt_label)
        self.options_layout = QFormLayout()
        tool_layout.addLayout(self.options_layout)
        self.buttons_layout = QVBoxLayout()
        tool_layout.addLayout(self.buttons_layout)
        self.tool_box.setVisible(False)
        layout.addWidget(self.tool_box)
        self.option_widgets: dict[str, QWidget] = {}
        self.action_buttons: dict[str, QPushButton] = {}
        self._tool_key: object = None
        self._actions_key: object = None

        self.form_box = QGroupBox("參數")
        self.form_layout = QFormLayout(self.form_box)
        self.form_box.setVisible(False)
        layout.addWidget(self.form_box)
        self._form_mode: str | None = None
        self._form_key: object = None
        self.fields: dict[str, QLineEdit] = {}
        self._evaluate: Callable[[str], float] = float
        self.units: DocUnits = MMGS
        #: unit text of each field of the open form (the stored unit, ``mm`` / ``度``)
        self._field_units: dict[str, str] = {}

        # the spline form: a table of its points (with the tangent weight and angle where it has a handle)
        self.spline_box = QGroupBox("雲形線參數")
        spline_layout = QVBoxLayout(self.spline_box)
        self.spline_closed = QCheckBox("封閉的雲形線")
        self.spline_closed.toggled.connect(self._on_spline_closed)
        spline_layout.addWidget(self.spline_closed)
        self.spline_table = QTableWidget(0, len(SPLINE_COLUMNS))
        self.spline_table.setHorizontalHeaderLabels([label for _key, label in SPLINE_COLUMNS])
        self.spline_table.setToolTip("X / Y（mm）移動通過點；力度與角度（度）屬於切線控制點（空白的格子輸入數字會自動加入控制點）")
        self.spline_table.setMinimumHeight(140)
        self.spline_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.spline_table.itemChanged.connect(self._on_spline_cell)
        spline_layout.addWidget(self.spline_table)
        self.spline_box.setVisible(False)
        layout.addWidget(self.spline_box)
        self._spline_key: object = None
        self._spline_rows: list[dict] = []
        self._filling_spline = False
        #: The sketch whose entities the constraint list is about (lets 點在圖元上 be named after its target).
        self.sketch_provider: Callable[[], Sketch | None] = lambda: None

        self._build_text_form(layout)
        self._build_instance_form(layout)

        self.title_label = QLabel("加入限制條件")
        layout.addWidget(self.title_label)
        self.hint_label = QLabel(HINT_NO_SELECTION)
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)
        self.list = QListWidget()
        self.list.setIconSize(QSize(24, 24))
        self.list.itemClicked.connect(self._on_item_clicked)
        layout.addWidget(self.list, 1)

    # -- block instance form -------------------------------------------------------------------

    def _build_instance_form(self, layout: QVBoxLayout) -> None:
        """The form of a block instance: its rotation and scale (editable after the insert) and the block's buttons."""
        self.instance_box = QGroupBox("區塊實例")
        form = QFormLayout(self.instance_box)
        self.instance_label = QLabel("")
        self.instance_angle = self._text_spin(QDoubleSpinBox(), -3600.0, 3600.0, 3, " °")
        self.instance_angle.setObjectName("instance_angle")
        self.instance_scale = self._text_spin(QDoubleSpinBox(), 0.001, 1000.0, 4, " ×")
        self.instance_scale.setObjectName("instance_scale")
        self.instance_edit_button = QPushButton("編輯區塊")
        self.instance_explode_button = QPushButton("分解區塊")
        buttons = QHBoxLayout()
        buttons.addWidget(self.instance_edit_button)
        buttons.addWidget(self.instance_explode_button)
        form.addRow("區塊", self.instance_label)
        form.addRow("旋轉角度", self.instance_angle)
        form.addRow("縮放比例", self.instance_scale)
        form.addRow(buttons)
        self.instance_box.setVisible(False)
        layout.addWidget(self.instance_box)
        self._instance_id: str | None = None
        self._filling_instance = False
        self.instance_angle.editingFinished.connect(lambda: self._emit_instance("angle", self.instance_angle.value()))
        self.instance_scale.editingFinished.connect(lambda: self._emit_instance("scale", self.instance_scale.value()))
        self.instance_edit_button.clicked.connect(lambda: self._instance_button("edit"))
        self.instance_explode_button.clicked.connect(lambda: self._instance_button("explode"))

    def _emit_instance(self, key: str, value: float) -> None:
        if self._filling_instance or self._instance_id is None:
            return
        self.instance_edited.emit(self._instance_id, key, float(value))

    def _instance_button(self, key: str) -> None:
        if self._instance_id is not None:
            self.instance_action.emit(self._instance_id, key)

    def set_instance(self, inst_id: str | None, values: dict | None = None) -> None:
        """Show the form of block instance ``inst_id`` (``values``: name, angle, scale); None hides it."""
        if inst_id is None:
            self._instance_id = None
            self.instance_box.setVisible(False)
            return
        values = values or {}
        self._filling_instance = True
        try:
            self._instance_id = inst_id
            self.instance_label.setText(str(values.get("name", inst_id)))
            self.instance_angle.setValue(float(values.get("angle", 0.0)))
            self.instance_scale.setValue(float(values.get("scale", 1.0)))
            self.instance_box.setVisible(True)
        finally:
            self._filling_instance = False

    # -- text form -----------------------------------------------------------------------------

    def _build_text_form(self, layout: QVBoxLayout) -> None:
        """The form of a 文字 entity: content, font, size, angle, style, alignment and the curve it follows."""
        from shincad.sketch import text as text_engine

        self.text_box = QGroupBox("文字")
        form = QFormLayout(self.text_box)
        self.text_content = QPlainTextEdit()
        self.text_content.setFixedHeight(64)
        self.text_content.setToolTip("文字內容（可多行）")
        self.text_font = QComboBox()
        self.text_font.setEditable(True)
        self.text_font.addItems(text_engine.available_fonts())
        self.text_font.setToolTip(f"字型（預設 {text_engine.DEFAULT_FONT}；缺字會自動換用其他字型，中文不會變成方框）")
        self.text_height = self._text_spin(QDoubleSpinBox(), 0.1, 5000.0, 2, " mm")
        self.text_angle = self._text_spin(QDoubleSpinBox(), -360.0, 360.0, 2, " °")
        self.text_bold = QCheckBox("粗體")
        self.text_italic = QCheckBox("斜體")
        style_row = QHBoxLayout()
        style_row.addWidget(self.text_bold)
        style_row.addWidget(self.text_italic)
        self.text_width = self._text_spin(QSpinBox(), 10, 500, 0, " %")
        self.text_spacing = self._text_spin(QSpinBox(), 10, 500, 0, " %")
        self.text_align = QComboBox()
        for value, label in TEXT_ALIGNS:
            self.text_align.addItem(label, value)
        self.text_curve = QComboBox()
        self.text_curve.setToolTip("選一條草圖曲線，文字會沿它排列；拖曳文字的起點可沿曲線滑動")
        self.text_flip = QCheckBox("反向（改走另一個方向與另一側）")
        form.addRow("內容", self.text_content)
        form.addRow("字型", self.text_font)
        form.addRow("字高", self.text_height)
        form.addRow("角度", self.text_angle)
        form.addRow("樣式", style_row)
        form.addRow("字寬", self.text_width)
        form.addRow("字距", self.text_spacing)
        form.addRow("對齊", self.text_align)
        form.addRow("沿曲線", self.text_curve)
        form.addRow("", self.text_flip)
        self.text_box.setVisible(False)
        layout.addWidget(self.text_box)
        self._text_id: str | None = None
        self._text_values: dict = {}
        self._filling_text = False
        self._text_timer = QTimer(self)
        self._text_timer.setSingleShot(True)
        self._text_timer.setInterval(TEXT_DELAY_MS)
        self._text_timer.timeout.connect(lambda: self._emit_text("text", self.text_content.toPlainText()))
        self.text_content.textChanged.connect(self._on_text_typed)
        self.text_font.lineEdit().editingFinished.connect(lambda: self._emit_text("font", self.text_font.currentText().strip()))
        self.text_font.activated.connect(lambda _i: self._emit_text("font", self.text_font.currentText().strip()))
        self.text_height.editingFinished.connect(lambda: self._emit_text("height", self.text_height.value()))
        self.text_angle.editingFinished.connect(lambda: self._emit_text("angle", self.text_angle.value()))
        self.text_width.editingFinished.connect(lambda: self._emit_text("width_factor", float(self.text_width.value())))
        self.text_spacing.editingFinished.connect(lambda: self._emit_text("spacing", float(self.text_spacing.value())))
        self.text_bold.toggled.connect(lambda v: self._emit_text("bold", bool(v)))
        self.text_italic.toggled.connect(lambda v: self._emit_text("italic", bool(v)))
        self.text_flip.toggled.connect(lambda v: self._emit_text("flip", bool(v)))
        self.text_align.activated.connect(lambda _i: self._emit_text("halign", self.text_align.currentData()))
        self.text_curve.activated.connect(lambda _i: self._emit_text("curve", self.text_curve.currentData() or ""))

    @staticmethod
    def _text_spin(spin, low, high, decimals, suffix):  # type: ignore[no-untyped-def]
        spin.setRange(low, high)
        if decimals:
            spin.setDecimals(decimals)
        spin.setSuffix(suffix)
        spin.setKeyboardTracking(False)
        return spin

    def _on_text_typed(self) -> None:
        if not self._filling_text and self._text_id is not None:
            self._text_timer.start()

    def _emit_text(self, key: str, value: object) -> None:
        if self._filling_text or self._text_id is None:
            return
        if self._text_values.get(key) == value:  # nothing changed (editingFinished fires on focus loss too)
            return
        if key == "text":
            self._text_timer.stop()
        self._text_values[key] = value
        self.text_edited.emit(self._text_id, key, value)

    def flush_text(self) -> None:
        """Apply a content edit that is still waiting for its delay (before the sketch is closed or saved)."""
        if self._text_timer.isActive():
            self._text_timer.stop()
            self._emit_text("text", self.text_content.toPlainText())

    def set_text(self, text_id: str | None, values: dict | None = None) -> None:
        """Show the form for text ``text_id`` with ``values`` (``Workspace.text_values``); None hides it."""
        if text_id is None:
            if self._text_id is not None:
                self.flush_text()
                self._text_id = None
                self._text_values = {}
            self.text_box.setVisible(False)
            return
        values = values or {}
        if text_id == self._text_id and values == self._text_values and self.text_box.isVisible():
            return
        if text_id != self._text_id:
            self.flush_text()
        self._filling_text = True
        try:
            self._text_id = text_id
            self._text_values = dict(values)
            if self.text_content.toPlainText() != values["text"]:
                self.text_content.setPlainText(values["text"])
            from shincad.sketch import text as text_engine

            self.text_font.setCurrentText(values["font"] or text_engine.DEFAULT_FONT)
            self.text_height.setValue(values["height"])
            self.text_angle.setValue(values["angle"])
            self.text_width.setValue(int(round(values["width_factor"])))
            self.text_spacing.setValue(int(round(values["spacing"])))
            self.text_bold.setChecked(values["bold"])
            self.text_italic.setChecked(values["italic"])
            self.text_flip.setChecked(values["flip"])
            self.text_align.setCurrentIndex(max(0, self.text_align.findData(values["halign"])))
            self.text_curve.clear()
            self.text_curve.addItem("（無，沿水平方向）", "")
            for curve_id, label in values.get("curves", []):
                self.text_curve.addItem(label, curve_id)
            self.text_curve.setCurrentIndex(max(0, self.text_curve.findData(values["curve"])))
            self.text_box.setVisible(True)
        finally:
            self._filling_text = False

    def _header_button(self, icon_name: str, tip: str, signal: Signal) -> QToolButton:
        button = QToolButton(self)
        button.setIcon(icon(icon_name))
        button.setIconSize(QSize(24, 24))
        button.setAutoRaise(True)
        button.setToolTip(tip)
        button.clicked.connect(lambda: signal.emit())
        return button

    def set_title(self, text: str, icon_name: str = "sketch") -> None:
        """Header of the property manager (SolidWorks shows 「直線」, 「加入限制條件」…)."""
        if text != self.title_label_main.text():
            self.title_label_main.setText(text)
        self.icon_label.setPixmap(icon(icon_name).pixmap(28, 28))

    def focus_constraints(self) -> None:
        """Put the keyboard focus on the constraint list."""
        self.list.setFocus()
        if self.list.count() and self.list.currentRow() < 0:
            self.list.setCurrentRow(0)

    def set_status(self, text: str, *, problem: bool) -> None:
        self.status_label.setText(text)
        self.status_label.setStyleSheet("color: #c0392b;" if problem else "")

    def set_evaluator(self, evaluate: Callable[[str], float]) -> None:
        """Function turning field text (numbers or parameter expressions) into a number."""
        self._evaluate = evaluate

    def set_units(self, units: DocUnits) -> None:
        """The document's units: lengths and angles in the fields are shown and typed in them (the signals carry mm / degrees)."""
        self.units = units

    def _factor(self, kind: str | None) -> float:
        if kind == "length":
            return self.units.length_factor
        return ANGLE_UNITS[self.units.angle] if kind == "angle" else 1.0

    def _shown(self, value: float, kind: str | None) -> str:
        factor = self._factor(kind)
        return _number_text(value) if factor == 1.0 else display_text(value / factor)

    def _unit_name(self, unit: str) -> str:
        kind = _kind_of_unit(unit)
        if kind == "length":
            return self.units.length
        if kind == "angle":
            return "度" if self.units.angle == "deg" else "rad"
        return unit

    def _number(self, text: str, kind: str | None) -> float:
        """Stored value (mm / degrees) of field text: in the document's unit, or with a unit of its own (``1in``)."""
        if kind is None:
            return self._evaluate(text)
        return parse_quantity(text, kind, self.units, self._evaluate)

    # -- tool settings -------------------------------------------------------------------------

    def set_tool(self, tool: Tool | None) -> None:
        """Show the guidance, settings and buttons of ``tool`` (None or a tool without any hides the box)."""
        self._tool_key = tool
        self._actions_key = None
        while self.options_layout.rowCount():
            self.options_layout.removeRow(0)
        self.option_widgets = {}
        self._clear_buttons()
        if tool is None or not (tool.option_defs or tool.prompt or tool.actions()):
            self.tool_box.setVisible(False)
            return
        self.tool_box.setTitle(tool.label)
        for option in tool.option_defs:
            widget = self._make_option_widget(option, tool.options.get(option.key, option.default))
            self.option_widgets[option.key] = widget
            self.options_layout.addRow(f"{option.label}（{option.unit}）" if option.unit else option.label, widget)
        self.tool_box.setVisible(True)
        self.refresh_tool(tool)

    def refresh_tool(self, tool: Tool) -> None:
        """Update the guidance line and the button row (cheap; called after every tool event)."""
        if tool is not self._tool_key:
            return
        self.prompt_label.setText(tool.prompt)
        self.prompt_label.setVisible(bool(tool.prompt))
        actions = tool.actions()
        if actions == self._actions_key:
            return
        self._actions_key = actions
        self._clear_buttons()
        for key, label in actions:
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, k=key: self.action_invoked.emit(k))
            self.buttons_layout.addWidget(button)
            self.action_buttons[key] = button

    def _clear_buttons(self) -> None:
        for button in self.action_buttons.values():
            self.buttons_layout.removeWidget(button)
            button.hide()  # deleteLater alone leaves it painted until the event loop runs
            button.setParent(None)
            button.deleteLater()
        self.action_buttons = {}

    def _make_option_widget(self, option: Option, value: object) -> QWidget:
        key = option.key
        if option.kind == "float":
            spin = QDoubleSpinBox()
            spin.setDecimals(3)
            spin.setRange(option.minimum if option.minimum is not None else -1e6, 1e6)
            spin.setValue(float(value))  # type: ignore[arg-type]
            spin.valueChanged.connect(lambda v, k=key: self.option_changed.emit(k, float(v)))
            return spin
        if option.kind == "int":
            box = QSpinBox()
            box.setRange(int(option.minimum) if option.minimum is not None else 1, 1000)
            box.setValue(int(value))  # type: ignore[call-overload]
            box.valueChanged.connect(lambda v, k=key: self.option_changed.emit(k, int(v)))
            return box
        if option.kind == "bool":
            check = QCheckBox()
            check.setChecked(bool(value))
            check.toggled.connect(lambda v, k=key: self.option_changed.emit(k, bool(v)))
            return check
        if option.kind == "str":
            edit = QLineEdit(str(value))
            edit.editingFinished.connect(lambda k=key, e=edit: self.option_changed.emit(k, e.text()))
            return edit
        combo = QComboBox()
        for choice, label in option.choices:
            combo.addItem(label, choice)
        index = combo.findData(value)
        combo.setCurrentIndex(max(index, 0))
        combo.currentIndexChanged.connect(lambda _i, k=key, c=combo: self.option_changed.emit(k, c.currentData()))
        return combo

    def set_option_value(self, key: str, value: object) -> None:
        """Show ``value`` in the widget of option ``key`` without announcing a change."""
        widget = self.option_widgets.get(key)
        if widget is None:
            return
        widget.blockSignals(True)
        try:
            if isinstance(widget, QDoubleSpinBox):
                widget.setValue(float(value))  # type: ignore[arg-type]
            elif isinstance(widget, QSpinBox):
                widget.setValue(int(value))  # type: ignore[call-overload]
            elif isinstance(widget, QCheckBox):
                widget.setChecked(bool(value))
            elif isinstance(widget, QComboBox):
                widget.setCurrentIndex(max(widget.findData(value), 0))
            elif isinstance(widget, QLineEdit):
                widget.setText(str(value))
        finally:
            widget.blockSignals(False)

    # -- property form -----------------------------------------------------------------------

    @property
    def form_mode(self) -> str | None:
        return self._form_mode

    def set_properties(self, mode: str | None, key: object, values: dict[str, float]) -> None:
        """Show the fields of ``mode`` (None hides the form).

        ``key`` identifies what the form is about; the fields are rebuilt when it
        changes and otherwise refreshed without disturbing a field being typed in.
        """
        if mode is None:
            if self._form_mode is not None:
                self._clear_form()
            return
        if mode != self._form_mode or key != self._form_key:
            self._clear_form()
            self._form_mode, self._form_key = mode, key
            self.form_box.setTitle("參數（輸入後按 Enter 完成這一段）" if mode == "drawing_line" else "參數")
            for name, label, unit in FORM_FIELDS[mode]:
                self._field_units[name] = unit
                edit = QLineEdit(self._shown(values.get(name, 0.0), _kind_of_unit(unit)))
                edit.setToolTip("輸入數值後按 Enter 套用（可用全域參數的運算式）")
                edit.returnPressed.connect(lambda n=name: self._on_entered(n))
                self.fields[name] = edit
                self.form_layout.addRow(f"{label}（{self._unit_name(unit)}）", edit)
            self.form_box.setVisible(True)
            return
        for name, edit in self.fields.items():
            if name in values and not edit.hasFocus():
                edit.setText(self._shown(values[name], _kind_of_unit(self._field_units.get(name, ""))))

    # -- spline table ------------------------------------------------------------------------

    def set_spline(self, spline_id: str | None, rows: list[dict], closed: bool = False) -> None:
        """Show the table of a spline's points (None hides it); a cell being edited is left alone."""
        if spline_id is None:
            if self._spline_key is not None:
                self._spline_key = None
                self._spline_rows = []
            self.spline_box.setVisible(False)
            return
        rebuild = spline_id != self._spline_key or len(rows) != self.spline_table.rowCount()
        if not rebuild and rows == self._spline_rows and closed == self.spline_closed.isChecked():
            self.spline_box.setVisible(True)
            return
        if not rebuild and self.spline_table.state() == QTableWidget.State.EditingState:
            return
        self._filling_spline = True
        try:
            self._spline_key = spline_id
            self._spline_rows = [dict(row) for row in rows]
            self.spline_closed.blockSignals(True)
            self.spline_closed.setChecked(closed)
            self.spline_closed.blockSignals(False)
            if rebuild:
                self.spline_table.setRowCount(len(rows))
                self.spline_table.setVerticalHeaderLabels([str(i + 1) for i in range(len(rows))])
            for r, row in enumerate(rows):
                for c, (key, _label) in enumerate(SPLINE_COLUMNS):
                    value = row.get(key)
                    item = self.spline_table.item(r, c)
                    if item is None:
                        item = QTableWidgetItem()
                        self.spline_table.setItem(r, c, item)
                    item.setText("" if value is None else self._shown(float(value), SPLINE_KINDS.get(key)))
            self.spline_box.setVisible(True)
        finally:
            self._filling_spline = False

    def _on_spline_cell(self, item: QTableWidgetItem) -> None:
        if self._filling_spline or self._spline_key is None:
            return
        key = SPLINE_COLUMNS[item.column()][0]
        try:
            value = self._number(item.text(), SPLINE_KINDS.get(key))
        except ValueError as exc:
            self.set_status(str(exc), problem=True)
            return
        self.spline_edited.emit(str(self._spline_key), item.row(), key, float(value))

    def _on_spline_closed(self, checked: bool) -> None:
        if self._spline_key is not None and not self._filling_spline:
            self.spline_closed_toggled.emit(str(self._spline_key), checked)

    def _clear_form(self) -> None:
        while self.form_layout.rowCount():
            self.form_layout.removeRow(0)
        self.fields = {}
        self._form_mode = None
        self._form_key = None
        self.form_box.setVisible(False)

    def field_values(self) -> dict[str, float]:
        """Current numbers of the fields; raises ``ValueError`` for text that does not evaluate."""
        return {name: self._number(edit.text(), _kind_of_unit(self._field_units.get(name, ""))) for name, edit in self.fields.items()}

    def _on_entered(self, name: str) -> None:
        if self._form_mode is None:
            return
        try:
            values = self.field_values()
        except ValueError as exc:
            self.set_status(str(exc), problem=True)
            return
        self.property_entered.emit(self._form_mode, values, name)

    # -- constraint list ----------------------------------------------------------------------

    def set_constraints(self, items: list[tuple[str, tuple[str, ...]]], selected: int) -> None:
        self.list.clear()
        sketch = self.sketch_provider()
        for name, refs in items:
            label = relation_label_for(sketch, name, refs) if sketch is not None else relation_label(name)
            item = QListWidgetItem(icon(name), label)
            item.setData(Qt.ItemDataRole.UserRole, (name, refs))
            self.list.addItem(item)
        if items:
            self.hint_label.setText(f"已選取 {selected} 個圖元，點選要加入的限制條件：")
        elif selected:
            self.hint_label.setText(f"已選取 {selected} 個圖元，沒有可用的限制條件。")
        else:
            self.hint_label.setText(HINT_NO_SELECTION)

    def labels(self) -> list[str]:
        return [self.list.item(i).text() for i in range(self.list.count())]

    def choose(self, label: str) -> bool:
        """Activate the entry with the given text (as a click would)."""
        for index in range(self.list.count()):
            if self.list.item(index).text() == label:
                self._on_item_clicked(self.list.item(index))
                return True
        return False

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        name, refs = item.data(Qt.ItemDataRole.UserRole)
        self.constraint_chosen.emit(name, refs)
