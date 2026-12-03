"""設計庫 page of the assembly window's task pane: standard parts (screws, nuts, washers, bearings, pins).

Pick a standard, a size and a length, then 插入. With a hole (a cylindrical face) selected in the view the part is
placed and mated like SolidWorks' Smart Fasteners; a flat face selected as well becomes the stop face it sits on.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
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

__all__ = ["DesignLibraryPanel"]

_KEY_ROLE = int(Qt.ItemDataRole.UserRole)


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
        self.tree = QTreeWidget()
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
        self.status = QLabel("")
        self.status.setWordWrap(True)
        column.addWidget(self.status)
        column.addStretch(0)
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
