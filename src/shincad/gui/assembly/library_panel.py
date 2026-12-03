"""設計庫 page of the assembly window's task pane: standard parts (screws, nuts, washers, bearings, pins).

Pick a standard, a size and a length, then 插入. With a hole (a cylindrical face) selected in the view the part is
placed and mated like SolidWorks' Smart Fasteners; a flat face selected as well becomes the stop face it sits on.
"""

from __future__ import annotations

import json
from collections.abc import Callable

from PySide6.QtCore import QMimeData, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QLabel,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shincad import stdparts
from shincad.assembly import nested
from shincad.assembly.library import library
from shincad.gui.assembly.controller import AssemblyController
from shincad.gui.selection import SelectionModel
from shincad.kernel.topology import list_faces

__all__ = ["DesignLibraryPanel", "STDPART_MIME"]

_KEY_ROLE = int(Qt.ItemDataRole.UserRole)
#: Mime type of a standard part dragged out of the 設計庫 (JSON of the ``stdpart_insert`` parameters).
STDPART_MIME = "application/x-shincad-stdpart"


class _StandardTree(QTreeWidget):
    """The list of standards; dragging an entry out carries the standard with the size and length chosen below."""

    def __init__(self) -> None:
        super().__init__()
        self.params_for: Callable[[str], dict] = lambda key: {}
        self.setDragEnabled(True)
        self.setDragDropMode(QTreeWidget.DragDropMode.DragOnly)

    def mimeTypes(self) -> list[str]:
        return [STDPART_MIME]

    def mimeData(self, items) -> QMimeData:  # type: ignore[no-untyped-def]
        data = QMimeData()
        keys = [i.data(0, _KEY_ROLE) for i in items if i.data(0, _KEY_ROLE)]
        if keys:
            data.setData(STDPART_MIME, json.dumps(self.params_for(keys[0])).encode("utf-8"))
        return data


class DesignLibraryPanel(QWidget):
    """The task pane's 設計庫 page."""

    #: A short status text (shown in the status bar).
    message = Signal(str)

    def __init__(self, controller: AssemblyController, selection: SelectionModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.selection = selection
        column = QVBoxLayout(self)
        column.setContentsMargins(8, 8, 8, 8)
        column.addWidget(QLabel("<b>設計庫</b>　標準件"))
        self.tree = _StandardTree()
        self.tree.params_for = self.params_of
        self.tree.setHeaderHidden(True)
        self.tree.setMinimumHeight(150)
        groups: dict[str, QTreeWidgetItem] = {}
        for kind in stdparts.all_standards():
            group = groups.get(kind.group)
            if group is None:
                group = QTreeWidgetItem(self.tree, [kind.group])
                group.setFlags(group.flags() & ~Qt.ItemFlag.ItemIsSelectable)
                groups[kind.group] = group
            item = QTreeWidgetItem(group, [f"{kind.standard}　{kind.label}"])
            item.setData(0, _KEY_ROLE, kind.key)
        self.tree.expandAll()
        column.addWidget(self.tree, 1)
        form = QFormLayout()
        self.size_combo = QComboBox()
        self.length_combo = QComboBox()
        self.length_label = QLabel("長度 (mm)")
        form.addRow("尺寸", self.size_combo)
        form.addRow(self.length_label, self.length_combo)
        column.addLayout(form)
        self.designation = QLabel("")
        self.designation.setStyleSheet("font-weight: bold;")
        column.addWidget(self.designation)
        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color: #55606e;")
        column.addWidget(self.hint)
        self.insert_button = QPushButton("插入")
        self.insert_button.setToolTip(
            "把標準件插入組合件。先在圖形區選一個孔（圓柱面）和一個承靠的平面，就會自動放進孔裡並加上同軸心與重合結合（智慧扣件）"
        )
        column.addWidget(self.insert_button)
        column.addWidget(QLabel("<b>智慧扣件</b>　在孔（或孔陣列）裡一次放入螺釘、墊圈與螺帽"))
        self.washer_check = QCheckBox("螺釘頭下加平墊圈")
        self.nut_check = QCheckBox("另一側加螺帽")
        self.nut_washer_check = QCheckBox("螺帽下加平墊圈")
        self.spring_check = QCheckBox("螺帽下加彈簧墊圈")
        self.thin_nut_check = QCheckBox("用薄螺帽（ISO 4035）")
        self.similar_check = QCheckBox("相同的孔全部填滿（孔陣列）")
        self.similar_check.setChecked(True)
        self.nut_check.setChecked(True)
        for box in (self.washer_check, self.nut_check, self.nut_washer_check, self.spring_check, self.thin_nut_check, self.similar_check):
            column.addWidget(box)
        self.smart_button = QPushButton("智慧扣件（填滿選取的孔）")
        self.smart_button.setToolTip("先在圖形區選一個孔（圓柱面）；尺寸依孔徑、長度依孔深自動選，也可以用上面選好的標準件類型與尺寸（螺釘類）。")
        column.addWidget(self.smart_button)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        column.addWidget(self.status)
        column.addStretch(0)
        #: ``() -> [x, y, z] | None``: the direction towards the viewer (the window gives the camera's).
        self.toward_provider: Callable[[], list[float] | None] = lambda: None
        #: ``(part file path) -> bool``: the window lets the part follow the cursor until a click drops it.
        self.placement_starter: Callable[[str], bool] | None = None
        self.smart_button.clicked.connect(lambda: self.smart_fasteners())
        self.tree.currentItemChanged.connect(self._standard_changed)
        self.tree.itemDoubleClicked.connect(lambda *_: self.insert())
        self.size_combo.currentIndexChanged.connect(self._size_changed)
        self.length_combo.currentIndexChanged.connect(self._update_labels)
        self.insert_button.clicked.connect(lambda: self.insert())
        selection.changed.connect(self._update_labels)
        first = self.tree.topLevelItem(0)
        if first is not None and first.childCount():
            self.tree.setCurrentItem(first.child(0))

    # -- the choice ------------------------------------------------------------------------------

    @property
    def standard(self) -> stdparts.StdPart | None:
        item = self.tree.currentItem()
        key = item.data(0, _KEY_ROLE) if item is not None else None
        return stdparts.get_standard(key) if key else None

    def choose(self, standard: str, size: str | None = None, length: float | None = None) -> None:
        """Select a standard (and size / length) programmatically (what a click in the tree and the boxes does)."""
        wanted = stdparts.get_standard(standard).key
        for i in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(i)
            for j in range(group.childCount()):
                if group.child(j).data(0, _KEY_ROLE) == wanted:
                    self.tree.setCurrentItem(group.child(j))
        if size is not None:
            self.size_combo.setCurrentIndex(max(self.size_combo.findData(size), 0))
        if length is not None:
            self.length_combo.setCurrentIndex(max(self.length_combo.findData(float(length)), 0))

    def _standard_changed(self, *_args: object) -> None:
        kind = self.standard
        self.size_combo.blockSignals(True)
        self.size_combo.clear()
        if kind is not None:
            default = "M6" if "M6" in kind.sizes else ("6005" if "6005" in kind.sizes else kind.sizes[0])
            for size in kind.sizes:
                self.size_combo.addItem(size, size)
            self.size_combo.setCurrentIndex(self.size_combo.findData(default))
        self.size_combo.blockSignals(False)
        self._size_changed()

    def _size_changed(self, *_args: object) -> None:
        kind = self.standard
        size = self.size_combo.currentData()
        self.length_combo.blockSignals(True)
        self.length_combo.clear()
        lengths = kind.lengths(size) if kind is not None and size else ()
        for value in lengths:
            self.length_combo.addItem(f"{value:g}", float(value))
        if lengths:
            preferred = min(lengths, key=lambda v: abs(v - 20.0))
            self.length_combo.setCurrentIndex(self.length_combo.findData(float(preferred)))
        self.length_combo.setVisible(bool(lengths))
        self.length_label.setVisible(bool(lengths))
        self.length_combo.blockSignals(False)
        self._update_labels()

    def current_params(self) -> dict:
        kind = self.standard
        if kind is None:
            return {}
        params: dict = {"standard": kind.standard, "size": self.size_combo.currentData()}
        if kind.has_length and self.length_combo.currentData() is not None:
            params["length"] = float(self.length_combo.currentData())
        return params

    def params_of(self, key: str) -> dict:
        """``stdpart_insert`` parameters for standard ``key``: the size / length chosen now when it is the current standard."""
        kind = stdparts.get_standard(key)
        current = self.standard
        if current is not None and current.key == kind.key:
            return self.current_params()
        size = "M6" if "M6" in kind.sizes else ("6005" if "6005" in kind.sizes else kind.sizes[0])
        params: dict = {"standard": kind.standard, "size": size}
        lengths = kind.lengths(size)
        if kind.has_length and lengths:
            params["length"] = float(min(lengths, key=lambda v: abs(v - 20.0)))
        return params

    def _update_labels(self, *_args: object) -> None:
        params = self.current_params()
        if not params:
            self.designation.setText("")
            return
        try:
            _kind, spec = stdparts.spec_of(params["standard"], params["size"], params.get("length"))
            self.designation.setText(spec.designation)
        except ValueError:
            self.designation.setText("")
        hole, stop = self.fastener_picks()
        if hole is not None:
            self.hint.setText("已選取孔（圓柱面）" + ("與止擋面：插入時自動加同軸心與重合結合。" if stop is not None else "：插入時自動加同軸心結合；再選一個平面可以加重合。"))
        else:
            self.hint.setText("提示：先在圖形區選孔（圓柱面）與承靠的平面，再按「插入」會自動結合（智慧扣件）。")

    # -- smart fastener picks ----------------------------------------------------------------------------

    def fastener_picks(self) -> tuple[dict | None, dict | None]:
        """(hole, stop): the first selected cylindrical face and the first selected flat face, as command references."""
        hole: dict | None = None
        stop: dict | None = None
        assembly = self.controller.assembly
        for pick in self.selection.items():
            if pick.kind != "face" or not pick.key:
                continue
            component_id, index = nested.locate(assembly, pick.key, "face", pick.index)
            try:
                record = nested.component_record(assembly, component_id)
            except KeyError:
                continue
            shape, _error = library.load(record.part_path, record.config)
            if shape is None:
                continue
            faces = list_faces(shape)
            if not 0 <= index < len(faces):
                continue
            reference = {"component": component_id, "index": index}
            if faces[index].surface_type == "cylinder" and hole is None:
                hole = reference
            elif faces[index].surface_type == "plane" and stop is None:
                stop = reference
        return hole, stop

    # -- insert ------------------------------------------------------------------------------------------------

    def insert(self) -> bool:
        """Insert the chosen standard part (mated into the selected hole when there is one)."""
        params = self.current_params()
        if not params:
            return False
        hole, stop = self.fastener_picks()
        if hole is None and self.placement_starter is not None and self.controller.assembly.components:
            return self._place_by_click(params)
        if hole is not None:
            params["hole"] = hole
            if stop is not None:
                params["stop"] = stop
        result = self.controller.execute("stdpart_insert", params, report=False)
        if result.ok:
            mates = len(result.data.get("mates", []))
            text = f"已插入 {result.data['designation']}" + (f"，並自動加上 {mates} 個結合" if mates else "")
        else:
            text = result.message
        self.status.setStyleSheet("color: #55606e;" if result.ok else "color: #c0392b;")
        self.status.setText(text)
        self.message.emit(text)
        return result.ok

    def _place_by_click(self, params: dict) -> bool:
        """No hole picked: the standard part follows the cursor in the view and a click drops it (like 插入零組件)."""
        try:
            path = stdparts.ensure_part(params["standard"], params["size"], params.get("length"))
        except Exception as exc:  # noqa: BLE001  (generator failure)
            text = f"無法產生標準件：{exc}"
            ok = False
        else:
            ok = bool(self.placement_starter(str(path)))  # type: ignore[misc]
            text = "移動滑鼠到想放的位置，按一下放置標準件（Esc 取消）" if ok else "無法開始放置標準件"
        self.status.setStyleSheet("color: #55606e;" if ok else "color: #c0392b;")
        self.status.setText(text)
        self.message.emit(text)
        return ok

    # -- drop on a hole ------------------------------------------------------------------------------------------

    def drop_on_hole(self, params: dict, hole: dict, toward: list[float] | None = None) -> bool:
        """A standard part dragged from the library onto a hole: inserted and mated like 智慧扣件 (the head side is
        the end of the hole that faces the viewer)."""
        command = dict(params)
        command["hole"] = hole
        command["auto_stop"] = True
        if toward is not None:
            command["toward"] = toward
        return self._report(self.controller.execute("stdpart_insert", command, report=False), "已放入")

    def smart_fasteners(self, holes: list[dict] | None = None) -> bool:
        """智慧扣件: fill the selected hole (and the holes like it) with screw, washers and nut."""
        if holes is None:
            hole, _stop = self.fastener_picks()
            holes = [hole] if hole is not None else []
        if not holes:
            text = "請先在圖形區選取孔（圓柱面）"
            self.status.setStyleSheet("color: #c0392b;")
            self.status.setText(text)
            self.message.emit(text)
            return False
        params: dict = {
            "holes": holes, "similar": self.similar_check.isChecked(), "washer": self.washer_check.isChecked(),
            "nut": self.nut_check.isChecked(), "nut_washer": self.nut_washer_check.isChecked(),
            "spring_washer": self.spring_check.isChecked(),
        }
        if self.thin_nut_check.isChecked():
            params["nut_standard"] = "ISO 4035"
        kind = self.standard
        if kind is not None and kind.role == "screw":
            params["standard"] = kind.standard
        toward = self.toward_provider()
        if toward is not None:
            params["toward"] = toward
        return self._report(self.controller.execute("stdpart_smart_fasteners", params, report=False), "智慧扣件")

    def _report(self, result, label: str) -> bool:  # type: ignore[no-untyped-def]
        if result.ok:
            data = result.data
            if "fasteners" in data:
                text = f"智慧扣件：已在 {data['count']} 個孔放入扣件"
            else:
                mates = len(data.get("mates", []))
                text = f"{label} {data['designation']}" + (f"，並自動加上 {mates} 個結合" if mates else "")
        else:
            text = result.message
        self.status.setStyleSheet("color: #55606e;" if result.ok else "color: #c0392b;")
        self.status.setText(text)
        self.message.emit(text)
        return result.ok
