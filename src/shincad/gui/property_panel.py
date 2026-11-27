"""Property panel: a form generated from a feature type's JSON parameter schema."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QEvent, QObject, QSize, Signal
from PySide6.QtWidgets import (
    QSizePolicy,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from shincad.core.features import get_feature_type
from shincad.core.reference_features import describe_reference
from shincad.gui.document_controller import DocumentController
from shincad.gui.feature_tree import feature_icon_name, type_label
from shincad.gui.icons import icon
from shincad.gui.selection import SelectionModel, reference_from_pick

_UNSET = object()

IDLE_HINT = "在特徵樹連按兩下特徵即可編輯；或選取草圖後使用「插入」選單。"

KEY_LABELS = {
    "sketch": "草圖",
    "mode": "模式",
    "end": "終止條件",
    "depth": "深度 (mm)",
    "depth2": "反向深度 (mm)",
    "reverse": "反向",
    "dx": "長度 X (mm)",
    "dy": "長度 Y (mm)",
    "dz": "長度 Z (mm)",
    "x": "X (mm)",
    "y": "Y (mm)",
    "z": "Z (mm)",
    "radius": "半徑 (mm)",
    "height": "高度 (mm)",
    "axis": "軸向",
    "base": "基準",
    "offset": "偏移距離 (mm)",
    "flip": "反向",
    "edge": "邊",
    "points": "點（兩個）",
    "face": "圓柱／圓錐面",
    "planes": "平面（兩個）",
    "axis": "旋轉軸",
    "angle": "角度 (°)",
}
VALUE_LABELS = {
    "mode": {
        "add": "填料",
        "cut": "除料",
        "edge": "直線邊",
        "points": "兩點",
        "surface": "圓柱／圓錐面",
        "planes": "兩平面交線",
        "offset": "偏移距離",
        "angle": "角度",
    },
    "end": {
        "blind": "指定深度",
        "symmetric": "兩側對稱",
        "two_sided": "兩側不同深度",
        "through_all": "完全貫穿",
        "through_all_both": "完全貫穿（兩側）",
    },
}
# Depth fields that only matter for some "end" choices (extrude).
END_DEPTH_FIELDS = {
    "blind": {"depth"},
    "symmetric": {"depth"},
    "two_sided": {"depth", "depth2"},
}
DEPTH_KEYS = ("depth", "depth2")
# Fields that only matter for some "mode" choices of a feature type.
MODE_FIELDS = {
    "ref_axis": {"edge": {"edge"}, "points": {"points"}, "surface": {"face"}, "planes": {"planes"}},
    "ref_plane": {"offset": {"offset"}, "angle": {"axis", "angle"}},
}


@dataclass(frozen=True)
class RefSpec:
    """What a reference field accepts: reference kinds and how many of them."""

    accepts: tuple[str, ...]
    count: int = 1  # 1: the value is one reference dict; more: a list of exactly ``count``
    hint: str = "在 3D 視圖或特徵樹選取"


_PLANE_KINDS = ("datum", "face", "plane_feature")
#: Selection-box fields by (feature type, parameter). Later features add their own entries.
REFERENCE_FIELDS: dict[tuple[str, str], RefSpec] = {
    ("ref_plane", "base"): RefSpec(_PLANE_KINDS, hint="選取基準面或實體的平面"),
    ("ref_plane", "axis"): RefSpec(("edge", "axis_feature"), hint="選取旋轉軸（直線邊或基準軸）"),
    ("ref_axis", "edge"): RefSpec(("edge", "axis_feature"), hint="選取一條直線邊"),
    ("ref_axis", "points"): RefSpec(("vertex",), count=2, hint="依序選取兩個頂點"),
    ("ref_axis", "face"): RefSpec(("face",), hint="選取圓柱面或圓錐面"),
    ("ref_axis", "planes"): RefSpec(_PLANE_KINDS, count=2, hint="選取兩個平面"),
}


def _format_number(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _parse_text(text: str) -> Any:
    """Blank -> _UNSET; numbers become int/float; anything else stays a string.

    A string for a number-only parameter is rejected by schema validation, which
    is what the user sees inline.
    """
    text = text.strip()
    if not text:
        return _UNSET
    for convert in (int, float):
        try:
            return convert(text)
        except ValueError:
            continue
    return text


def sketch_summary(sketch: Any) -> str:
    """One-line description of stored sketch data (plane, entity and constraint counts)."""
    if not isinstance(sketch, dict):
        return "（無草圖資料）"
    plane = sketch.get("plane")
    plane_text = "?"
    if isinstance(plane, dict):
        plane_text = plane.get("name") or "自訂平面"
    entities = sketch.get("entities") or []
    constraints = sketch.get("constraints") or []
    return f"平面：{plane_text}；圖元 {len(entities)} 個；約束 {len(constraints)} 個"


class ReferenceBox(QWidget):
    """SolidWorks-style selection box: click it, then pick in the 3D view or the tree.

    Holds persistent references (``core.reference_features`` dicts), one or
    ``spec.count`` of them. While it is *active* the property panel feeds it
    from the selection.
    """

    activated = Signal(object)
    value_changed = Signal()

    ACTIVE_STYLE = "QLineEdit { border: 2px solid #2d7de0; background: #eaf3ff; }"

    def __init__(self, spec: RefSpec, describe, parent: QWidget | None = None) -> None:  # type: ignore[no-untyped-def]
        super().__init__(parent)
        self.spec = spec
        self._describe = describe
        self._refs: list[dict] = []
        self.active = False
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.edit = QLineEdit()
        self.edit.setReadOnly(True)
        self.edit.setPlaceholderText(spec.hint)
        self.edit.installEventFilter(self)
        layout.addWidget(self.edit, 1)
        self.clear_button = QToolButton()
        self.clear_button.setText("×")
        self.clear_button.setToolTip("清除")
        self.clear_button.clicked.connect(lambda: self.set_value(None))
        layout.addWidget(self.clear_button)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # type: ignore[override]
        if obj is self.edit and event.type() == QEvent.Type.MouseButtonPress:
            self.activated.emit(self)
        return False

    def value(self) -> Any:
        """One reference dict (count 1), a list (count > 1), or None when empty."""
        if not self._refs:
            return None
        return self._refs[0] if self.spec.count == 1 else list(self._refs)

    def set_value(self, value: Any) -> None:
        if value is None:
            refs: list[dict] = []
        elif isinstance(value, dict):
            refs = [value]
        else:
            refs = [r for r in value if isinstance(r, dict)]
        refs = refs[-self.spec.count:]
        if refs == self._refs:
            return
        self._refs = refs
        self.edit.setText("、".join(self._describe(r) for r in refs))
        self.value_changed.emit()

    def accept(self, refs: list[dict]) -> None:
        """Take the references that fit (newest last) from the current selection."""
        fitting = [r for r in refs if r.get("kind") in self.spec.accepts]
        if fitting:
            self.set_value(fitting)

    def set_active(self, active: bool) -> None:
        self.active = active
        self.edit.setStyleSheet(self.ACTIVE_STYLE if active else "")


@dataclass
class _Field:
    key: str
    widget: QWidget
    read: Callable[[], Any]
    write: Callable[[Any], None]
    default: Any = _UNSET
    summary: bool = False


class PropertyPanel(QWidget):
    """Edit an existing feature, or fill in a new one; commands run through the controller."""

    #: A new feature was added; argument is its id.
    feature_created = Signal(str)
    #: The 編輯草圖 button was pressed; argument is the sketch feature id.
    edit_sketch_requested = Signal(str)
    #: The form was opened, closed or switched (the main window shows the confirmation corner).
    mode_changed = Signal()

    def __init__(self, controller: DocumentController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self._mode = "idle"
        self._feature_id: str | None = None
        self._type_name: str | None = None
        self._original: dict = {}
        self._original_name = ""
        self._fields: dict[str, _Field] = {}
        self._hidden: set[str] = set()
        self._busy = False
        self._selection: SelectionModel | None = None
        self._active_box: ReferenceBox | None = None

        layout = QVBoxLayout(self)
        # PropertyManager header: feature icon, title, and the ✓ / ✗ buttons.
        header = QHBoxLayout()
        self.icon_label = QLabel()
        self.icon_label.setFixedSize(28, 28)
        self.icon_label.setScaledContents(True)
        header.addWidget(self.icon_label)
        self.title_label = QLabel(IDLE_HINT)
        self.title_label.setWordWrap(True)
        # its text length must not change the dock's width (the 3D view would be resized)
        self.title_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        header.addWidget(self.title_label, 1)
        layout.addLayout(header)
        self.apply_button = QPushButton(icon("confirm"), "套用")
        self.cancel_button = QPushButton(icon("cancel"), "取消")
        confirm_row = QHBoxLayout()
        for button in (self.apply_button, self.cancel_button):
            button.setIconSize(QSize(20, 20))
            confirm_row.addWidget(button)
        confirm_row.addStretch(1)
        layout.addLayout(confirm_row)
        self._form_host = QWidget()
        self._form = QFormLayout(self._form_host)
        self._form.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._form_host)
        self.edit_sketch_button = QPushButton("編輯草圖")
        self.edit_sketch_button.setEnabled(False)
        self.edit_sketch_button.clicked.connect(self._on_edit_sketch)
        layout.addWidget(self.edit_sketch_button)
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #c0392b;")
        layout.addWidget(self.error_label)
        self.apply_button.clicked.connect(self.apply)
        self.cancel_button.clicked.connect(self.cancel)
        layout.addStretch(1)

        self._sketch_editing_enabled = False
        controller.changed.connect(self._on_document_changed)
        controller.replaced.connect(self.clear)
        self.clear()

    # -- public API ---------------------------------------------------------------------

    @property
    def mode(self) -> str:
        """"idle", "edit" or "new"."""
        return self._mode

    @property
    def feature_id(self) -> str | None:
        return self._feature_id

    def set_selection_model(self, selection: SelectionModel) -> None:
        """Let reference fields take their values from the 3D / tree selection."""
        self._selection = selection
        selection.changed.connect(self._on_selection_changed)

    def reference_box(self, key: str) -> ReferenceBox:
        """The selection box of parameter ``key`` (tests and tooling)."""
        widget = self._fields[key].widget
        assert isinstance(widget, ReferenceBox)
        return widget

    def activate_reference(self, key: str) -> None:
        """Make the box of ``key`` the one the next selection fills."""
        self._activate_box(self.reference_box(key))

    def set_sketch_editing_enabled(self, enabled: bool) -> None:
        """Wave 3 hook: enables the 編輯草圖 button for sketch features."""
        self._sketch_editing_enabled = enabled
        self.edit_sketch_button.setEnabled(enabled)

    def clear(self) -> None:
        self._mode = "idle"
        self._feature_id = None
        self._type_name = None
        self._clear_form()
        self.title_label.setText(IDLE_HINT)
        self.icon_label.clear()
        self.icon_label.setVisible(False)
        self.error_label.setText("")
        self.edit_sketch_button.setVisible(False)
        self.apply_button.setVisible(False)
        self.cancel_button.setVisible(False)
        self.mode_changed.emit()

    def edit_feature(self, feature_id: str) -> bool:
        part = self.controller.part
        if part is None:
            return False
        try:
            feature = part.find(feature_id)
        except KeyError:
            return False
        if not self._known_type(feature.type):
            self.clear()
            self.error_label.setText(f"找不到特徵型別 '{feature.type}'，無法編輯")
            return False
        self._mode = "edit"
        self._feature_id = feature_id
        self._type_name = feature.type
        self._original = dict(feature.params)
        self._original_name = feature.name
        self._build_form(feature.type, feature.params, feature.name)
        self.title_label.setText(f"編輯特徵：{feature.name}")
        self._show_icon(feature.type, feature.params)
        self.apply_button.setText("套用")
        self._show_buttons(is_sketch=feature.type == "sketch")
        status = part.statuses.get(feature_id)
        self.error_label.setText(status.message if status is not None and status.state == "error" else "")
        return True

    def new_feature(self, type_name: str, initial: dict | None = None) -> bool:
        """Show an empty form for a feature to be added; ``initial`` overrides defaults."""
        if self.controller.part is None or not self._known_type(type_name):
            return False
        self._mode = "new"
        self._feature_id = None
        self._type_name = type_name
        self._original = {}
        self._original_name = ""
        self._build_form(type_name, dict(initial or {}), "")
        self._fill_from_selection()
        self.title_label.setText(f"新增特徵：{type_label(type_name, initial)}")
        self._show_icon(type_name, initial or {})
        self.apply_button.setText("確定")
        self._show_buttons(is_sketch=False)
        self.error_label.setText("")
        return True

    def _show_icon(self, type_name: str, params: dict) -> None:
        name = feature_icon_name(type_name, params)
        self.icon_label.setPixmap(icon(name).pixmap(28, 28) if name else icon("part").pixmap(28, 28))
        self.icon_label.setVisible(True)
        self.mode_changed.emit()

    def field_widget(self, key: str) -> QWidget:
        return self._fields[key].widget

    def field_keys(self) -> list[str]:
        return list(self._fields)

    def visible_field_keys(self) -> list[str]:
        return [key for key in self._fields if key not in self._hidden]

    def set_field(self, key: str, value: Any) -> None:
        self._fields[key].write(value)

    def apply(self) -> bool:
        """Run feature_edit / feature_add; errors are shown inline. True on success."""
        if self._mode == "idle" or self.controller.part_id is None:
            return False
        if self._mode == "edit":
            payload = self._edit_payload()
            name = "feature_edit"
            if payload is None:
                self.error_label.setText("")
                return True
        else:
            payload = self._add_payload()
            name = "feature_add"
        self._busy = True
        try:
            result = self.controller.execute_checked(name, payload)
        finally:
            self._busy = False
        if not result.ok:
            self.error_label.setText(result.message)
            return False
        if self._mode == "new":
            created = result.data.get("feature_id", "")
            self.clear()
            self.feature_created.emit(created)
        else:
            self.edit_feature(self._feature_id)
        return True

    def cancel(self) -> None:
        self.clear()

    # -- form construction ---------------------------------------------------------------

    @staticmethod
    def _known_type(type_name: str) -> bool:
        try:
            get_feature_type(type_name)
        except KeyError:
            return False
        return True

    def _show_buttons(self, *, is_sketch: bool) -> None:
        self.apply_button.setVisible(True)
        self.cancel_button.setVisible(True)
        self.edit_sketch_button.setVisible(is_sketch)
        self.edit_sketch_button.setEnabled(is_sketch and self._sketch_editing_enabled)

    def _clear_form(self) -> None:
        self._active_box = None
        self._fields = {}
        self._hidden = set()
        while self._form.rowCount():
            self._form.removeRow(0)

    def _build_form(self, type_name: str, values: dict, name: str) -> None:
        self._clear_form()
        feature_type = get_feature_type(type_name)
        schema = feature_type.schema
        required = set(schema.get("required", []))
        name_edit = QLineEdit(name)
        name_edit.setPlaceholderText("（自動命名）")
        self._add_row("__name__", "名稱", name_edit, _text_field("__name__", name_edit))
        for key, prop in schema.get("properties", {}).items():
            if not isinstance(prop, dict):
                prop = {}
            field = self._make_field(type_name, key, prop, values.get(key, _UNSET))
            label = KEY_LABELS.get(key, key) + (" *" if key in required else "")
            self._add_row(key, label, field.widget, field, prop.get("description", ""))
        self._update_visibility()

    def _add_row(self, key: str, label: str, widget: QWidget, field: _Field, tip: str = "") -> None:
        if tip:
            widget.setToolTip(tip)
        self._form.addRow(label, widget)
        self._fields[key] = field

    def _make_field(self, type_name: str, key: str, prop: dict, value: Any) -> _Field:
        types = prop.get("type", [])
        types = [types] if isinstance(types, str) else list(types)
        default = prop.get("default", _UNSET)
        if key == "sketch" and type_name == "sketch":
            return self._summary_field(key, sketch_summary(value if value is not _UNSET else None))
        if key == "face_ref" and type_name == "sketch":
            text = "—" if value is _UNSET else self._describe(value)
            return self._summary_field(key, f"建立在：{text}")
        spec = REFERENCE_FIELDS.get((type_name, key))
        if spec is not None:
            return self._reference_box_field(key, spec, value)
        if key == "sketch" and "string" in types:
            return self._reference_field(key, value if value is not _UNSET else "")
        if "enum" in prop:
            return self._enum_field(key, prop["enum"], value, default)
        if "boolean" in types:
            return self._bool_field(key, value, default)
        if not types or set(types) <= {"number", "integer", "string"}:
            field = _text_field(key, QLineEdit())
            field.default = default
            initial = default if value is _UNSET else value
            if initial is not _UNSET:
                field.write(initial)
            return field
        summary = json.dumps(value, ensure_ascii=False) if value is not _UNSET else ""
        return self._summary_field(key, summary[:120] + ("…" if len(summary) > 120 else ""))

    def _describe(self, ref: Any) -> str:
        """zh-TW text of a reference, with feature names instead of ids."""
        part = self.controller.part

        def name_of(feature_id: str) -> str:
            if part is not None:
                for feature in part.features:
                    if feature.id == feature_id:
                        return feature.name
            return feature_id

        return describe_reference(ref, name_of)

    def _reference_box_field(self, key: str, spec: RefSpec, value: Any) -> _Field:
        box = ReferenceBox(spec, self._describe)
        if value is not _UNSET:
            box.set_value(value)
        box.activated.connect(self._activate_box)
        return _Field(
            key, box, lambda: _UNSET if box.value() is None else box.value(), box.set_value
        )

    def _activate_box(self, box: ReferenceBox) -> None:
        if self._active_box is not None and self._active_box is not box:
            self._active_box.set_active(False)
        self._active_box = box
        box.set_active(True)
        # whatever is selected right now already counts
        self._on_selection_changed()

    def _fill_from_selection(self) -> None:
        """New features start with the current selection in their first fitting boxes."""
        for field in self._fields.values():
            if isinstance(field.widget, ReferenceBox) and field.widget.value() is None:
                self._take_selection(field.widget)

    def _take_selection(self, box: ReferenceBox) -> None:
        part = self.controller.part
        if self._selection is None or part is None:
            return
        found: list[dict] = []
        for pick in self._selection.items():
            try:
                ref = reference_from_pick(pick, part.shape)
            except Exception:  # noqa: BLE001  (a pick that cannot become a reference is skipped)
                ref = None
            if ref is not None:
                found.append(ref)
        box.accept(found)

    def _on_selection_changed(self) -> None:
        if self._active_box is not None:
            self._take_selection(self._active_box)

    @staticmethod
    def _summary_field(key: str, text: str) -> _Field:
        label = QLabel(text)
        label.setWordWrap(True)
        return _Field(key, label, lambda: _UNSET, lambda _v: None, summary=True)

    def _enum_field(self, key: str, choices: list, value: Any, default: Any) -> _Field:
        combo = QComboBox()
        labels = VALUE_LABELS.get(key, {})
        for choice in choices:
            combo.addItem(labels.get(choice, str(choice)), choice)

        def write(v: Any) -> None:
            index = combo.findData(v)
            if index >= 0:
                combo.setCurrentIndex(index)

        initial = default if value is _UNSET else value
        if initial is not _UNSET:
            write(initial)
        combo.currentIndexChanged.connect(lambda *_: self._update_visibility())
        return _Field(key, combo, combo.currentData, write, default=default)

    @staticmethod
    def _bool_field(key: str, value: Any, default: Any) -> _Field:
        box = QCheckBox()
        initial = default if value is _UNSET else value
        box.setChecked(bool(initial) if initial is not _UNSET else False)
        return _Field(key, box, box.isChecked, lambda v: box.setChecked(bool(v)),
                      default=False if default is _UNSET else default)

    def _reference_field(self, key: str, current: str) -> _Field:
        """Combo of the sketch features of the part (shows names, stores ids)."""
        combo = QComboBox()
        part = self.controller.part
        ids = []
        if part is not None:
            for feature in part.features:
                if feature.type == "sketch":
                    combo.addItem(feature.name, feature.id)
                    ids.append(feature.id)
        if current and current not in ids:
            combo.addItem(f"{current}（無效）", current)
        combo.setCurrentIndex(max(0, combo.findData(current)) if current else -1)

        def write(v: Any) -> None:
            combo.setCurrentIndex(combo.findData(v))

        return _Field(key, combo, lambda: combo.currentData() if combo.currentIndex() >= 0 else _UNSET, write)

    def _update_visibility(self) -> None:
        mode_field = self._fields.get("mode")
        by_mode = MODE_FIELDS.get(self._type_name or "")
        if mode_field is not None and by_mode is not None and mode_field.read() in by_mode:
            needed_keys = by_mode[mode_field.read()]
            for key in set().union(*by_mode.values()):
                field = self._fields.get(key)
                if field is not None:
                    if key in needed_keys:
                        self._hidden.discard(key)
                    else:
                        self._hidden.add(key)
                    self._form.setRowVisible(field.widget, key in needed_keys)
        end_field = self._fields.get("end")
        if end_field is None:
            return
        needed = END_DEPTH_FIELDS.get(end_field.read(), set())
        for key in DEPTH_KEYS:
            field = self._fields.get(key)
            if field is not None:
                self._hidden.discard(key) if key in needed else self._hidden.add(key)
                self._form.setRowVisible(field.widget, key in needed)

    # -- reading the form -------------------------------------------------------------------

    def _active_fields(self):  # type: ignore[no-untyped-def]
        for key, field in self._fields.items():
            if key == "__name__" or field.summary or key in self._hidden:
                continue
            yield key, field

    def _name_text(self) -> str:
        return self._fields["__name__"].widget.text().strip()  # type: ignore[attr-defined]

    def _add_payload(self) -> dict:
        params = {}
        for key, field in self._active_fields():
            value = field.read()
            if value is not _UNSET:
                params[key] = value
        payload: dict = {"part_id": self.controller.part_id, "type": self._type_name, "params": params}
        if self._name_text():
            payload["name"] = self._name_text()
        elif self._type_name == "extrude":
            payload["name"] = self._default_extrude_name(params)
        return payload

    def _default_extrude_name(self, params: dict) -> str:
        """伸長填料N / 伸長除料N, counting extrudes of the same mode."""
        mode = params.get("mode", "add")
        part = self.controller.part
        same = sum(
            1 for f in (part.features if part is not None else [])
            if f.type == "extrude" and f.params.get("mode", "add") == mode
        )
        return f"{type_label('extrude', params)}{same + 1}"

    def _edit_payload(self) -> dict | None:
        """feature_edit parameters holding only what the form changed; None when nothing did."""
        changed: dict = {}
        for key, field in self._active_fields():
            value = field.read()
            if value is _UNSET:
                if key in self._original:
                    changed[key] = None
            elif key in self._original:
                if value != self._original[key]:
                    changed[key] = value
            elif value != field.default:
                changed[key] = value
        payload: dict = {"part_id": self.controller.part_id, "feature_id": self._feature_id}
        if changed:
            payload["params"] = changed
        if self._name_text() and self._name_text() != self._original_name:
            payload["name"] = self._name_text()
        return payload if len(payload) > 2 else None

    # -- events -----------------------------------------------------------------------------

    def _on_edit_sketch(self) -> None:
        if self._feature_id is not None:
            self.edit_sketch_requested.emit(self._feature_id)

    def _on_document_changed(self) -> None:
        if self._busy or self._mode != "edit" or self._feature_id is None:
            return
        part = self.controller.part
        if part is None or all(f.id != self._feature_id for f in part.features):
            self.clear()
        else:
            self.edit_feature(self._feature_id)


def _text_field(key: str, edit: QLineEdit) -> _Field:
    def read() -> Any:
        if key == "__name__":
            return edit.text()
        return _parse_text(edit.text())

    def write(value: Any) -> None:
        edit.setText("" if value is None or value is _UNSET else _format_number(value))

    return _Field(key, edit, read, write)
