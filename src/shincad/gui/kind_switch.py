"""PropertyManager 「圓角類型」 switch: 固定大小／可變大小／面／完整圓角／倒角 in one place (SolidWorks style).

A mixin of :class:`shincad.gui.property_panel.PropertyPanel`: the top row of the fillet and chamfer forms is a
combo listing all five kinds with icons. Choosing another fillet kind only changes ``fillet_type``; crossing between
圓角 and 倒角 rebuilds the form as the other feature type, keeping the picked edges / faces and the size. While
editing an existing feature the change is applied as one ``feature_retype`` command (one undo step).
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QComboBox

from shincad.core.features import get_feature_type
from shincad.gui.feature_tree import type_label
from shincad.gui.icons import icon

__all__ = ["KIND_CHOICES", "KIND_SWITCH_TYPES", "KindSwitchMixin"]

KIND_SWITCH_TYPES = ("fillet", "chamfer")
#: (kind id, label, icon name); the id is ``fillet:<fillet_type>`` or ``chamfer``.
KIND_CHOICES = (
    ("fillet:constant", "固定大小圓角", "fillet"),
    ("fillet:variable", "可變大小圓角", "fillet"),
    ("fillet:face", "面圓角", "fillet"),
    ("fillet:full", "完整圓角", "fillet"),
    ("chamfer", "倒角", "chamfer"),
)
KIND_KEY = "__kind__"


class KindSwitchMixin:
    """Methods of the panel that deal with the type switch (everything else is the panel's)."""

    # attributes supplied by PropertyPanel
    _fields: dict
    _type_name: str | None

    # -- form construction hooks -----------------------------------------------------------------

    def _add_kind_row(self, type_name: str, values: dict) -> None:
        """Called first when a fillet / chamfer form is built (the row goes on top)."""
        from shincad.gui.property_panel import _UNSET, _Field  # late: property_panel imports this module

        combo = QComboBox()
        combo.setToolTip("圓角類型：固定大小、可變大小、面、完整圓角，或改成倒角；已選的邊／面會保留")
        for kind, label, icon_name in KIND_CHOICES:
            combo.addItem(icon(icon_name), label, kind)
        current = self._kind_for(type_name, values.get("fillet_type", "constant"))
        combo.setCurrentIndex(max(0, combo.findData(current)))
        combo.currentIndexChanged.connect(lambda *_: self._on_kind_chosen())
        self._add_row(KIND_KEY, "圓角類型", combo, _Field(KIND_KEY, combo, lambda: _UNSET, lambda _v: None, summary=True))

    def _finish_kind_row(self) -> None:
        """Called last: the plain 圓角種類 row is replaced by the combo on top."""
        field = self._fields.get("fillet_type")
        if field is not None and KIND_KEY in self._fields:
            self._form.setRowVisible(field.widget, False)  # type: ignore[attr-defined]

    @staticmethod
    def _kind_for(type_name: str | None, fillet_type: Any) -> str:
        return "chamfer" if type_name == "chamfer" else f"fillet:{fillet_type or 'constant'}"

    def _sync_kind_combo(self) -> None:
        """Keep the combo in line when ``fillet_type`` was set from elsewhere (code, AI)."""
        field = self._fields.get(KIND_KEY)
        type_field = self._fields.get("fillet_type")
        if field is None or type_field is None or self._type_name != "fillet":
            return
        combo = field.widget
        index = combo.findData(self._kind_for("fillet", type_field.read()))  # type: ignore[attr-defined]
        if index >= 0 and index != combo.currentIndex():  # type: ignore[attr-defined]
            combo.blockSignals(True)  # type: ignore[attr-defined]
            combo.setCurrentIndex(index)  # type: ignore[attr-defined]
            combo.blockSignals(False)  # type: ignore[attr-defined]

    def current_kind(self) -> str | None:
        """The kind id shown now (``fillet:constant`` … ``chamfer``), None for other forms."""
        field = self._fields.get(KIND_KEY)
        return None if field is None else field.widget.currentData()  # type: ignore[attr-defined]

    def choose_kind(self, kind: str) -> bool:
        """Select a kind as the user would with the combo (also what tests and the AI-free paths use)."""
        field = self._fields.get(KIND_KEY)
        if field is None:
            return False
        combo = field.widget
        index = combo.findData(kind)  # type: ignore[attr-defined]
        if index < 0:
            return False
        combo.setCurrentIndex(index)  # type: ignore[attr-defined]
        return True

    # -- switching -------------------------------------------------------------------------------------

    def _on_kind_chosen(self) -> None:
        target = self.current_kind()
        if target is None:
            return
        if target.startswith("fillet:") and self._type_name == "fillet":
            self._fields["fillet_type"].write(target.split(":", 1)[1])  # runs the usual visibility + preview
            return
        if target == "chamfer" and self._type_name == "chamfer":
            return
        # rebuilding the form deletes this very combo: let its signal finish first
        QTimer.singleShot(0, lambda: self._switch_if_needed(target))

    def _switch_if_needed(self, target: str) -> None:
        if self.current_kind() != target:  # the form was closed or rebuilt meanwhile
            return
        self._switch_type("chamfer" if target == "chamfer" else "fillet", target)

    def _carried_values(self, target: str) -> dict:
        """What the form holds that still makes sense in the other feature type."""
        from shincad.gui.property_panel import _UNSET

        old = self._type_name
        old_kind = self._kind_for(old, self._fields["fillet_type"].read() if "fillet_type" in self._fields else None)
        carried: dict = {}

        def read(key: str) -> Any:
            field = self._fields.get(key)
            return _UNSET if field is None else field.read()

        edges_ok = old_kind in ("fillet:constant", "fillet:variable", "chamfer")
        if edges_ok and target in ("chamfer", "fillet:constant", "fillet:variable"):
            edges = read("edges")
            if edges is not _UNSET and edges:
                carried["edges"] = edges
        if old_kind in ("fillet:constant", "chamfer") and target in ("chamfer", "fillet:constant"):
            faces = read("faces")
            if faces is not _UNSET and faces:
                carried["faces"] = faces
        size = read("distance" if old == "chamfer" else "radius")
        if size is not _UNSET and size is not None and target != "fillet:variable" and target != "fillet:full":
            carried["distance" if target == "chamfer" else "radius"] = size
        return carried

    def _switch_type(self, new_type: str, target_kind: str) -> None:
        """Rebuild the form as ``new_type`` (圓角 <-> 倒角), keeping picks and size."""
        values = self._carried_values(target_kind)
        if new_type == "fillet":
            values["fillet_type"] = target_kind.split(":", 1)[1]
        name = self._fields["__name__"].widget.text().strip()  # type: ignore[attr-defined]
        self._type_name = new_type
        self._build_form(new_type, values, name)  # type: ignore[attr-defined]
        self._reselect_boxes()  # type: ignore[attr-defined]
        boxes = [f.widget for key, f in self._fields.items() if hasattr(f.widget, "refs") and key not in self._hidden]  # type: ignore[attr-defined]
        first = next((b for b in boxes if b.value() is None or b.spec.multi), None)
        if first is not None:
            self._activate_box(first)  # type: ignore[attr-defined]
        feature_type = get_feature_type(new_type)
        if self._mode == "new":  # type: ignore[attr-defined]
            self.title_label.setText(f"新增特徵：{type_label(new_type, values)}")  # type: ignore[attr-defined]
        else:
            self.title_label.setText(f"編輯特徵：{self._original_name}（改為{feature_type.label}）")  # type: ignore[attr-defined]
        self._show_icon(new_type, values)  # type: ignore[attr-defined]
        self.error_label.setText("")  # type: ignore[attr-defined]
        self._schedule_preview()  # type: ignore[attr-defined]

    def _retype_payload(self) -> dict:
        """``feature_retype`` parameters for an edited feature whose type was switched."""
        params = {}
        for key, field in self._active_fields():  # type: ignore[attr-defined]
            value = field.read()
            if value is not _unset():
                params[key] = value
        payload: dict = {
            "part_id": self.controller.part_id,  # type: ignore[attr-defined]
            "feature_id": self._feature_id,  # type: ignore[attr-defined]
            "type": self._type_name,
            "params": params,
        }
        name = self._name_text()  # type: ignore[attr-defined]
        if name and name != self._original_name:  # type: ignore[attr-defined]
            payload["name"] = name
        return payload


def _unset() -> Any:
    from shincad.gui.property_panel import _UNSET

    return _UNSET

