"""靜態應力分析 (SimulationXpress style): the wizard panel of the part window, the background run and the report.

The steps are tabs: 夾具, 外部負載, 材質, 執行, 結果. Every edit goes through the ``sim_*`` commands (so the AI assistant
and the panel share them); the solver runs in a worker thread with progress and cancel.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QProgressBar,
    QPushButton,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from shincad.assembly.animation_export import png_bytes
from shincad.core.doc_props import units_of
from shincad.core.materials import MaterialLibrary
from shincad.gui.actions import make_action
from shincad.gui.analysis_panels import place_near
from shincad.gui.image_export import ImageOptions, render_image_array
from shincad.gui.selection import reference_from_pick
from shincad.gui.simulation_display import PLOTS, SimulationDisplay
from shincad.kernel.mesh import tessellate_faces
from shincad.simulation import report as sim_report
from shincad.simulation.commands import cached_modal, cached_result, material_of_part, store_modal, store_result
from shincad.simulation.fem import Cancelled, SolverError
from shincad.simulation.modal import MAX_MODES, ModalResult, run_modal
from shincad.simulation.setup import LOAD_TYPES, StudyConfig, get_study
from shincad.simulation.study import StudyResult, effective_yield, run_study
from shincad.simulation.units import ResultUnits, result_units
from shincad.simulation.voxel import MESH_TARGETS

_logger = logging.getLogger("shincad.gui")
__all__ = ["SimulationPanel", "SimulationTools", "StudyRunner"]

MESH_KEYS = list(MESH_TARGETS)
_AXES = {"沿 +X": [1, 0, 0], "沿 −X": [-1, 0, 0], "沿 +Y": [0, 1, 0], "沿 −Y": [0, -1, 0], "沿 +Z": [0, 0, 1], "沿 −Z": [0, 0, -1]}
DIRECTION_ITEMS = ["垂直於面（壓向零件）", "沿所選的直線邊", *_AXES]
STRESS_PLOTS = tuple(k for k in PLOTS if k != "mode")  # the mode shapes have their own list
_PLOT_LABELS = {"vm": "von Mises 應力", "disp": "位移", "fos": "安全係數", "deformed": "變形形狀"}


class StudyRunner(QObject):
    """Runs ``run_study`` in a worker thread; the signals arrive in the GUI thread."""

    progress = Signal(float, str)
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._thread: threading.Thread | None = None
        self._cancel = False

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, shape, config: StudyConfig, material, modes: int | None = None) -> bool:  # type: ignore[no-untyped-def]
        """Run the stress study (or, with ``modes``, the 頻率分析 of that many modes)."""
        if self.running:
            return False
        self._cancel = False
        self._thread = threading.Thread(
            target=self._work, args=(shape, config, material, modes), daemon=True, name="shincad-stress-study"
        )
        self._thread.start()
        return True

    def cancel(self) -> None:
        self._cancel = True

    def join(self, timeout: float = 30.0) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def _work(self, shape, config, material, modes) -> None:  # type: ignore[no-untyped-def]
        try:
            if modes is None:
                result = run_study(shape, config, material, progress=self.progress.emit, cancelled=lambda: self._cancel)
            else:
                result = run_modal(shape, config, material, modes, progress=self.progress.emit, cancelled=lambda: self._cancel)
        except Cancelled:
            self.cancelled.emit()
        except (ValueError, SolverError) as exc:
            self.failed.emit(str(exc))
        except Exception as exc:  # noqa: BLE001  (a worker must never die silently)
            _logger.exception("stress study failed")
            self.failed.emit(f"分析失敗：{exc}")
        else:
            self.finished.emit(result)


class SimulationPanel(QWidget):
    """The wizard. A floating tool window next to the graphics area."""

    closed = Signal()

    def __init__(self, tools: "SimulationTools") -> None:
        super().__init__(tools.window, Qt.WindowType.Tool)
        self.tools = tools
        self.setWindowTitle("靜態應力分析")
        self.setObjectName("simulation_panel")
        self.runner = StudyRunner(self)
        self.runner.progress.connect(self._progress)
        self.runner.finished.connect(self._finished)
        self.runner.failed.connect(self._failed)
        self.runner.cancelled.connect(self._cancelled)
        self.result: StudyResult | None = None
        self._updating = False
        self.resize(380, 520)

        column = QVBoxLayout(self)
        self.tabs = QTabWidget()
        column.addWidget(self.tabs, 1)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        column.addWidget(self.message)
        self._build_fixtures()
        self._build_loads()
        self._build_material()
        self._build_run()
        self._build_results()

    # -- tabs -----------------------------------------------------------------------------------------

    def _page(self, title: str) -> QVBoxLayout:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.tabs.addTab(page, title)
        return layout

    def _build_fixtures(self) -> None:
        layout = self._page("1 夾具")
        hint = QLabel("夾具：在圖形區選取要固定的面（可選好幾個），再按「新增夾具」。夾具的面三個方向都不能移動。")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.fixture_list = QListWidget()
        layout.addWidget(self.fixture_list, 1)
        row = QHBoxLayout()
        self.add_fixture_button = QPushButton("新增夾具（使用所選的面）")
        self.remove_fixture_button = QPushButton("刪除")
        row.addWidget(self.add_fixture_button, 1)
        row.addWidget(self.remove_fixture_button)
        layout.addLayout(row)
        self.add_fixture_button.clicked.connect(self.add_fixture)
        self.remove_fixture_button.clicked.connect(lambda: self._remove(self.fixture_list))

    def _build_loads(self) -> None:
        layout = self._page("2 外部負載")
        hint = QLabel("負載：先選取要受力的面，設定大小與方向，再按「新增負載」。力是所有所選面的總和；壓力以 MPa 作用在面上。")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.load_list = QListWidget()
        layout.addWidget(self.load_list, 1)
        form = QFormLayout()
        self.load_type = QComboBox()
        for key, label in LOAD_TYPES.items():
            self.load_type.addItem(label, key)
        self.load_value = QDoubleSpinBox()
        self.load_value.setRange(0.001, 1e9)
        self.load_value.setDecimals(3)
        self.load_value.setValue(100.0)
        self.load_value.setSuffix(" N")
        self.load_direction = QComboBox()
        self.load_direction.addItems(DIRECTION_ITEMS)
        self.load_reverse = QCheckBox("反向（拉出零件）")
        form.addRow("類型", self.load_type)
        form.addRow("大小", self.load_value)
        form.addRow("方向", self.load_direction)
        form.addRow("", self.load_reverse)
        layout.addLayout(form)
        row = QHBoxLayout()
        self.add_load_button = QPushButton("新增負載（使用所選的面）")
        self.remove_load_button = QPushButton("刪除")
        row.addWidget(self.add_load_button, 1)
        row.addWidget(self.remove_load_button)
        layout.addLayout(row)
        self.load_type.currentIndexChanged.connect(self._load_type_changed)
        self.add_load_button.clicked.connect(self.add_load)
        self.remove_load_button.clicked.connect(lambda: self._remove(self.load_list))

    def _build_material(self) -> None:
        layout = self._page("3 材質")
        self.material_label = QLabel("")
        self.material_label.setWordWrap(True)
        self.material_label.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self.material_label)
        form = QFormLayout()
        self.material_combo = QComboBox()
        form.addRow("從材質庫選擇", self.material_combo)
        self.apply_material_button = QPushButton("套用到零件")
        form.addRow("", self.apply_material_button)
        self.yield_spin = QDoubleSpinBox()
        self.yield_spin.setRange(0.0, 100000.0)
        self.yield_spin.setDecimals(1)
        self.yield_spin.setSuffix(" MPa")
        self.yield_spin.setSpecialValueText("用材質的值")
        self.yield_spin.setToolTip("覆寫材質的降伏強度（安全係數 = 降伏強度 ÷ von Mises 應力）；0＝用材質的值")
        form.addRow("降伏強度", self.yield_spin)
        layout.addLayout(form)
        layout.addStretch(1)
        self.apply_material_button.clicked.connect(self.apply_material)
        self.yield_spin.editingFinished.connect(self._yield_edited)

    def _build_run(self) -> None:
        layout = self._page("4 執行")
        self.mesh_label = QLabel("")
        layout.addWidget(self.mesh_label)
        self.mesh_slider = QSlider(Qt.Orientation.Horizontal)
        self.mesh_slider.setRange(0, len(MESH_KEYS) - 1)
        self.mesh_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.mesh_slider.setTickInterval(1)
        self.mesh_slider.setPageStep(1)
        layout.addWidget(self.mesh_slider)
        note = QLabel("網格越細越準也越慢：粗約數秒、中約數秒到十幾秒、細約十幾秒（依零件而定）；壁很薄的零件請用細網格。")
        note.setWordWrap(True)
        layout.addWidget(note)
        row = QHBoxLayout()
        self.run_button = QPushButton("執行分析")
        self.cancel_button = QPushButton("取消")
        self.cancel_button.setEnabled(False)
        row.addWidget(self.run_button, 1)
        row.addWidget(self.cancel_button)
        layout.addLayout(row)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        layout.addWidget(self.progress)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        group = QGroupBox("頻率分析（自然頻率）")
        box = QVBoxLayout(group)
        hint = QLabel("用上面的夾具與網格，算零件最低的幾個自然頻率（不需要負載）。點一個模態看振型。")
        hint.setWordWrap(True)
        box.addWidget(hint)
        row = QHBoxLayout()
        self.modes_spin = QSpinBox()
        self.modes_spin.setRange(1, MAX_MODES)
        self.modes_spin.setValue(5)
        self.modes_spin.setSuffix(" 個模態")
        self.frequency_button = QPushButton("計算自然頻率")
        row.addWidget(self.modes_spin)
        row.addWidget(self.frequency_button, 1)
        box.addLayout(row)
        self.mode_list = QListWidget()
        self.mode_list.setMaximumHeight(110)
        box.addWidget(self.mode_list)
        layout.addWidget(group)
        layout.addStretch(1)
        self.frequency_button.clicked.connect(self.run_frequency)
        self.mode_list.currentRowChanged.connect(self.show_mode)
        self.mesh_slider.valueChanged.connect(self._mesh_changed)
        self.run_button.clicked.connect(self.run)
        self.cancel_button.clicked.connect(self.runner.cancel)

    def _build_results(self) -> None:
        layout = self._page("5 結果")
        form = QFormLayout()
        self.plot_combo = QComboBox()
        for key in STRESS_PLOTS:
            self.plot_combo.addItem(_PLOT_LABELS[key], key)
        self.scale_spin = QDoubleSpinBox()
        self.scale_spin.setRange(0.0, 1e6)
        self.scale_spin.setDecimals(1)
        self.scale_spin.setValue(1.0)
        self.scale_spin.setPrefix("× ")
        self.scale_spin.setToolTip("變形的誇大倍數（位移圖與變形形狀用）")
        self.scale_slider = QSlider(Qt.Orientation.Horizontal)
        self.scale_slider.setRange(0, 1000)
        self.marker_check = QCheckBox("標示最大／最小值")
        self.marker_check.setChecked(True)
        form.addRow("顯示", self.plot_combo)
        form.addRow("變形比例", self.scale_spin)
        form.addRow("", self.scale_slider)
        form.addRow("", self.marker_check)
        self.probe_check = QCheckBox("探測：點選模型表面看數值")
        self.probe_check.setToolTip("開啟後在模型表面點一下，標出該點目前顯示項目的數值（再點一次加一個，關閉探測會清除）")
        form.addRow("", self.probe_check)
        layout.addLayout(form)
        self.probe_label = QLabel("")
        self.probe_label.setWordWrap(True)
        layout.addWidget(self.probe_label)
        self.summary = QLabel("還沒有結果。")
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self.summary, 1)
        row = QHBoxLayout()
        self.report_button = QPushButton("結果報告…")
        self.clear_button = QPushButton("關閉結果圖")
        row.addWidget(self.report_button)
        row.addWidget(self.clear_button)
        layout.addLayout(row)
        self.plot_combo.currentIndexChanged.connect(lambda *_: self.show_plot())
        self.scale_spin.valueChanged.connect(self._scale_spin_changed)
        self.scale_slider.valueChanged.connect(self._scale_slider_changed)
        self.marker_check.toggled.connect(lambda *_: self.show_plot())
        self.probe_check.toggled.connect(self._probe_toggled)
        self.report_button.clicked.connect(lambda: self.save_report())
        self.clear_button.clicked.connect(self.clear_plot)

    # -- state -----------------------------------------------------------------------------------------

    @property
    def controller(self):  # type: ignore[no-untyped-def]
        return self.tools.controller

    def config(self) -> StudyConfig | None:
        part_id = self.controller.part_id
        if part_id is None:
            return None
        try:
            return get_study(self.controller.document, part_id)
        except ValueError:
            return StudyConfig(part_id)

    def refresh(self) -> None:
        """Re-read the stored study into the lists, the material page and the buttons."""
        config = self.config()
        part = self.controller.part
        self._updating = True
        try:
            self.fixture_list.clear()
            self.load_list.clear()
            if config is not None:
                for f in config.fixtures:
                    self.fixture_list.addItem(self._entry(f.id, f"{f.name}（{len(f.faces)} 個面）"))
                for load in config.loads:
                    unit = "N" if load.type == "force" else "MPa"
                    text = f"{load.name}：{LOAD_TYPES[load.type]} {load.magnitude:g} {unit}（{len(load.faces)} 個面）"
                    self.load_list.addItem(self._entry(load.id, text))
                self.mesh_slider.setValue(MESH_KEYS.index(config.mesh))
                self.yield_spin.setValue(config.yield_strength or 0.0)
            self._fill_materials(part)
        finally:
            self._updating = False
        self._mesh_changed()
        self._load_type_changed()
        self.refresh_buttons()

    @staticmethod
    def _entry(item_id: str, text: str) -> QListWidgetItem:
        item = QListWidgetItem(text)
        item.setData(Qt.ItemDataRole.UserRole, item_id)
        return item

    def _fill_materials(self, part) -> None:  # type: ignore[no-untyped-def]
        library = MaterialLibrary.load()
        self.material_combo.clear()
        for name in library.names():
            self.material_combo.addItem(name, name)
        material = material_of_part(part) if part is not None else None
        config = self.config()
        if material is None:
            self.material_label.setText("<b>零件還沒有指定材質。</b>請從材質庫選一個，再按「套用到零件」。")
            return
        index = self.material_combo.findData(material.name)
        if index >= 0:
            self.material_combo.setCurrentIndex(index)
        used = effective_yield(material, config.yield_strength if config else None)
        yield_text = f"{used:g} MPa" if used else "未給（無法算安全係數）"
        self.material_label.setText(
            f"<b>{material.name}</b><br>彈性係數 E = {material.elastic_modulus:g} GPa　浦松比 ν = {material.poisson_ratio:g}"
            f"<br>降伏強度 = {yield_text}"
        )

    def refresh_buttons(self) -> None:
        faces = self.tools.selected_faces()
        running = self.runner.running
        self.add_fixture_button.setEnabled(bool(faces) and not running)
        self.add_load_button.setEnabled(bool(faces) and not running)
        self.remove_fixture_button.setEnabled(self.fixture_list.count() > 0 and not running)
        self.remove_load_button.setEnabled(self.load_list.count() > 0 and not running)
        self.run_button.setEnabled(not running)
        self.frequency_button.setEnabled(not running)
        self.cancel_button.setEnabled(running)
        self.mesh_slider.setEnabled(not running)

    @staticmethod
    def _selected_id(widget: QListWidget) -> str | None:
        item = widget.currentItem() or (widget.item(widget.count() - 1) if widget.count() else None)
        return None if item is None else item.data(Qt.ItemDataRole.UserRole)

    # -- editing the study -----------------------------------------------------------------------------

    def _report(self, text: str) -> None:
        self.message.setText(text)

    def add_fixture(self) -> bool:
        faces = self.tools.selected_faces()
        if not faces:
            self._report("請先在圖形區選取要固定的面。")
            return False
        result = self.controller.execute("sim_fixture_add", {"part_id": self.controller.part_id, "faces": faces})
        self._report("" if result.ok else result.message)
        return result.ok

    def add_load(self) -> bool:
        faces = self.tools.selected_faces()
        if not faces:
            self._report("請先在圖形區選取要受力的面。")
            return False
        params: dict = {
            "part_id": self.controller.part_id, "type": self.load_type.currentData(), "faces": faces,
            "magnitude": self.load_value.value(), "reverse": self.load_reverse.isChecked(),
        }
        if self.load_type.currentData() == "force":
            text = self.load_direction.currentText()
            if text in _AXES:
                params["direction"] = {"mode": "vector", "vector": _AXES[text]}
            elif text == DIRECTION_ITEMS[1]:
                edge = self.tools.selected_edge()
                if edge is None:
                    self._report("方向要沿直線邊：請在選取的面之外再選一條直線邊。")
                    return False
                params["direction"] = {"mode": "edge", "edge": edge}
        result = self.controller.execute("sim_load_add", params)
        self._report("" if result.ok else result.message)
        return result.ok

    def _remove(self, widget: QListWidget) -> bool:
        target = self._selected_id(widget)
        if target is None:
            return False
        return self.controller.execute("sim_remove", {"part_id": self.controller.part_id, "id": target}).ok

    def _load_type_changed(self, *_args: object) -> None:
        force = self.load_type.currentData() == "force"
        self.load_value.setSuffix(" N" if force else " MPa")
        self.load_direction.setEnabled(force)

    def apply_material(self) -> bool:
        name = self.material_combo.currentData()
        if not name:
            return False
        result = self.controller.execute("part_material_set", {"part_id": self.controller.part_id, "name": name})
        self._report("" if result.ok else result.message)
        self.refresh()
        return result.ok

    def _yield_edited(self) -> None:
        if self._updating:
            return
        value = self.yield_spin.value()
        self.controller.execute("sim_study_set", {"part_id": self.controller.part_id, "yield_strength": value or None})

    def set_mesh(self, key: str) -> None:
        self.mesh_slider.setValue(MESH_KEYS.index(key))

    def _mesh_changed(self, *_args: object) -> None:
        key = MESH_KEYS[self.mesh_slider.value()]
        label, target = MESH_TARGETS[key]
        self.mesh_label.setText(f"網格密度：<b>{label}</b>（約 {target:,} 個單元）")
        if self._updating:
            return
        config = self.config()
        if config is not None and config.mesh != key:
            self.controller.execute("sim_study_set", {"part_id": self.controller.part_id, "mesh": key})

    # -- running ---------------------------------------------------------------------------------------

    def run(self) -> bool:
        """Start the analysis in a worker thread; False when something is missing (the message says what)."""
        part = self.controller.part
        config = self.config()
        if part is None or config is None or part.shape is None:
            self._report("零件還沒有實體可分析。")
            return False
        material = material_of_part(part)
        if material is None:
            self.tabs.setCurrentIndex(2)
            self._report("請先指定材質（第 3 步），應力分析需要彈性係數。")
            return False
        problems = config.missing()
        if problems:
            self.tabs.setCurrentIndex(0 if not config.fixtures else 1)
            self._report("，".join(problems) + "。")
            return False
        self.clear_plot()
        self.progress.setValue(0)
        self.status.setText("準備中…")
        self._report("")
        if not self.runner.start(part.shape, config, material):
            return False
        self.refresh_buttons()
        return True

    def _progress(self, fraction: float, text: str) -> None:
        self.progress.setValue(int(round(fraction * 100)))
        self.status.setText(text)

    def run_frequency(self) -> bool:
        """Start the 頻率分析 in the worker thread; False when something is missing (the message says what)."""
        part = self.controller.part
        config = self.config()
        if part is None or config is None or part.shape is None:
            self._report("零件還沒有實體可分析。")
            return False
        material = material_of_part(part)
        if material is None:
            self.tabs.setCurrentIndex(2)
            self._report("請先指定材質（第 3 步），頻率分析需要彈性係數與密度。")
            return False
        if not config.fixtures:
            self.tabs.setCurrentIndex(0)
            self._report("尚未設定夾具（頻率分析要有固定的面）。")
            return False
        self.clear_plot()
        self.progress.setValue(0)
        self.status.setText("準備中…")
        self._report("")
        if not self.runner.start(part.shape, config, material, self.modes_spin.value()):
            return False
        self.refresh_buttons()
        return True

    def _modal_finished(self, result: ModalResult) -> None:
        part = self.controller.part
        if part is None or result.source_shape is not part.shape:
            self.status.setText("模型在分析期間改變了，結果已作廢，請重新執行。")
            self.refresh_buttons()
            return
        store_modal(self.controller.document, part.id, result)
        self.progress.setValue(100)
        self.status.setText(f"完成：{result.count} 個模態，{result.mesh.n_elements:,} 個單元，{result.seconds:.1f} 秒")
        self.refresh_buttons()
        self._fill_modes(result)
        if result.warnings:
            self._report("；".join(result.warnings))
        self.show_mode(0)

    def _fill_modes(self, result: ModalResult | None) -> None:
        self.mode_list.blockSignals(True)
        self.mode_list.clear()
        if result is not None:
            for i, f in enumerate(result.frequencies):
                self.mode_list.addItem(f"模態 {i + 1}：{f:,.1f} Hz")
        self.mode_list.blockSignals(False)
        if result is not None and result.count:
            self.mode_list.setCurrentRow(0)

    def current_modal(self) -> ModalResult | None:
        part = self.controller.part
        return None if part is None else cached_modal(self.controller.document, part.id)

    def show_mode(self, row: int) -> None:
        """Draw mode ``row`` (0-based) as a deformed shape coloured by the relative displacement."""
        modal = self.current_modal()
        if modal is None or not 0 <= row < modal.count:
            return
        if self.mode_list.currentRow() != row:
            self.mode_list.blockSignals(True)
            self.mode_list.setCurrentRow(row)
            self.mode_list.blockSignals(False)
        shape = modal.as_result(row)
        self.tools.show_mode_plot(shape, shape.auto_deformation_scale())
        self.summary.setText(f"模態 {row + 1}：{modal.frequencies[row]:,.1f} Hz（振型為相對位移，已放大顯示）")

    def _finished(self, result: StudyResult | ModalResult) -> None:
        if isinstance(result, ModalResult):
            self._modal_finished(result)
            return
        part = self.controller.part
        if part is None or result.source_shape is not part.shape:
            self.status.setText("模型在分析期間改變了，結果已作廢，請重新執行。")
            self.refresh_buttons()
            return
        store_result(self.controller.document, part.id, result)
        self.result = result
        self.progress.setValue(100)
        s = result.stats
        self.status.setText(f"完成：{s['elements']:,} 個單元，{s['iterations']} 次迭代，{s['total_seconds']:.1f} 秒")
        self.refresh_buttons()
        scale = result.auto_deformation_scale()
        self._updating = True
        try:
            self.scale_spin.setMaximum(max(scale * 5.0, 10.0))
            self.scale_spin.setValue(round(scale, 1) if scale >= 1 else scale)
            self.scale_slider.setValue(self._slider_from_scale(self.scale_spin.value()))
            self.plot_combo.setCurrentIndex(0)
        finally:
            self._updating = False
        self.tabs.setCurrentIndex(4)
        self.show_plot()
        self._update_summary()

    def _failed(self, text: str) -> None:
        self.status.setText("")
        self._report(text)
        self.refresh_buttons()

    def _cancelled(self) -> None:
        self.status.setText("已取消")
        self.progress.setValue(0)
        self.refresh_buttons()

    def wait(self, timeout: float = 120.0) -> None:
        """Block until the worker has ended and its signals were handled (tests and shutdown)."""
        self.runner.join(timeout)
        QApplication.processEvents()
        QApplication.processEvents()

    # -- results ---------------------------------------------------------------------------------------

    def _slider_from_scale(self, value: float) -> int:
        top = max(self.scale_spin.maximum(), 1e-9)
        return int(round(1000.0 * value / top))

    def _scale_spin_changed(self, *_args: object) -> None:
        if self._updating:
            return
        self._updating = True
        try:
            self.scale_slider.setValue(self._slider_from_scale(self.scale_spin.value()))
        finally:
            self._updating = False
        self.show_plot()

    def _scale_slider_changed(self, position: int) -> None:
        if self._updating:
            return
        self._updating = True
        try:
            self.scale_spin.setValue(self.scale_spin.maximum() * position / 1000.0)
        finally:
            self._updating = False
        self.show_plot()

    def current_result(self) -> StudyResult | None:
        part = self.controller.part
        return None if part is None else cached_result(self.controller.document, part.id)

    def show_plot(self, key: str | None = None) -> None:
        if self._updating:
            return
        result = self.current_result()
        if result is None:
            self.tools.clear_plot()
            return
        if key is not None:
            self._updating = True
            try:
                self.plot_combo.setCurrentIndex(max(self.plot_combo.findData(key), 0))
            finally:
                self._updating = False
        self.result = result
        self.tools.show_result_plot(result, str(self.plot_combo.currentData()), self.scale_spin.value(), self.marker_check.isChecked())
        self._update_summary()

    def clear_plot(self) -> None:
        self.tools.clear_plot()

    def _probe_toggled(self, on: bool) -> None:
        self.tools.set_probe(on)
        if not on:
            self.probe_label.setText("")

    def _update_summary(self) -> None:
        result = self.current_result()
        if result is None:
            self.summary.setText("還沒有結果（模型或設定改變後結果會作廢，請重新執行）。")
            return
        part = self.controller.part
        rows = sim_report.summary_lines(result, part.name if part else "", self.tools.units())
        shown = [f"{label}：{value}" for label, value in rows[2:6]]
        good = (result.stats["min_factor_of_safety"] or 0.0) >= 1.0
        color = "#17803d" if good else "#b91c1c"
        text = "<br>".join(shown) + f"<br><b style='color:{color}'>{rows[6][1]}</b>"
        if result.warnings:
            text += "<br><i>" + "；".join(result.warnings) + "</i>"
        self.summary.setText(text)

    def save_report(self, path: str | None = None, *, width: int = 900, height: int = 560) -> Path | None:
        """結果報告: one HTML file with the summary and the four result pictures (asks for the file name unless given)."""
        result = self.current_result()
        if result is None:
            self._report("還沒有結果可以做報告。")
            return None
        part = self.controller.part
        if path is None:
            name = f"{part.name if part else '零件'}_應力分析報告.html"
            path, _ = QFileDialog.getSaveFileName(self, "儲存結果報告", str(Path.home() / name), "HTML 報告 (*.html)")
            if not path:
                return None
        images = self.tools.render_report_images(result, self.scale_spin.value(), width, height)
        Path(path).write_text(sim_report.build_html(result, part.name if part else "", images, self.tools.units()), encoding="utf-8")
        self._report(f"報告已儲存：{path}")
        self.show_plot()  # the pictures changed the plot: show the chosen one again
        return Path(path)

    # -- closing ---------------------------------------------------------------------------------------

    def closeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if self.runner.running:
            self.runner.cancel()
        self.closed.emit()
        super().closeEvent(event)


class SimulationTools(QObject):
    """Owns the 靜態應力分析 action, the panel and what is drawn in the part window."""

    def __init__(self, window: QMainWindow) -> None:
        super().__init__(window)
        self.window = window
        self.controller = window.controller  # type: ignore[attr-defined]
        self.display = SimulationDisplay(window.viewport, window.analysis.display)  # type: ignore[attr-defined]
        self.action: QAction = make_action(
            window, "靜態應力分析", "stress_analysis",
            "SimulationXpress 式的靜態應力分析：設定夾具與負載，算出應力、位移與安全係數", self.toggle, checkable=True,
        )
        self.stress_action: QAction = self.action  # the same button under the action id ``simulation.stress`` (tutorials, S-key bar)
        self.panel: SimulationPanel | None = None
        self._meshes_for: object | None = None
        self._meshes: list = []
        self._deformation_scale = 0.0
        window.selection.changed.connect(self._selection_changed)  # type: ignore[attr-defined]
        self.controller.view_changed.connect(self._study_changed)
        self.controller.changed.connect(self._model_changed)

    # -- opening ---------------------------------------------------------------------------------------

    def toggle(self, checked: bool = False) -> None:
        if self.action.isChecked():
            if not self.open():
                self.action.setChecked(False)
        else:
            self.close()

    def open(self) -> bool:
        part = self.controller.part
        if part is None or part.shape is None:
            self.window.statusBar().showMessage("沒有實體可分析", 5000)  # type: ignore[attr-defined]
            return False
        if self.panel is None:
            self.panel = SimulationPanel(self)
            self.panel.closed.connect(self._panel_closed)
        self.window.analysis.stop()  # type: ignore[attr-defined]  (one colour display at a time)
        self.panel.refresh()
        place_near(self.panel, self.window.viewport)  # type: ignore[attr-defined]
        self.panel.show()
        self.panel.raise_()
        self.action.setChecked(True)
        self._draw_setup()
        if self.panel.current_result() is not None:
            self.panel.show_plot()
        return True

    def close(self) -> None:
        if self.panel is not None:
            self.panel.hide()
            self.panel.closed.emit()

    def _panel_closed(self) -> None:
        if self.panel is not None and self.panel.probe_check.isChecked():
            self.panel.probe_check.setChecked(False)
        self.display.clear_all()
        self.action.blockSignals(True)
        self.action.setChecked(False)
        self.action.blockSignals(False)

    def shutdown(self) -> None:
        if self.panel is not None:
            self.panel.runner.cancel()
            self.panel.runner.join(10.0)

    def refresh_state(self) -> None:
        window = self.window
        frozen = window.sketch_editor.active or window.sketch3d_editor.active or self.controller.locked  # type: ignore[attr-defined]
        self.action.setEnabled(self.controller.display_shape is not None and not frozen)

    def command_items(self) -> list:
        return [self.action]

    # -- selection --------------------------------------------------------------------------------------

    def selected_faces(self) -> list[dict]:
        """Persistent references of the selected faces of the part's solid."""
        part = self.controller.part
        if part is None or part.shape is None:
            return []
        out = []
        for pick in self.window.selection.of_kind("face"):  # type: ignore[attr-defined]
            ref = reference_from_pick(pick, self.controller.display_shape)
            if ref is not None:
                out.append(ref)
        return out

    def selected_edge(self) -> dict | None:
        pick = self.window.selection.first("edge")  # type: ignore[attr-defined]
        return None if pick is None else reference_from_pick(pick, self.controller.display_shape)

    def _selection_changed(self) -> None:
        if self.panel is not None and self.panel.isVisible():
            self.panel.refresh_buttons()

    # -- drawing ----------------------------------------------------------------------------------------

    @staticmethod
    def _diagonal(shape) -> float:  # type: ignore[no-untyped-def]
        box = shape.BoundingBox()
        return float(np.linalg.norm([box.xlen, box.ylen, box.zlen]))

    def _face_meshes(self, shape) -> list:  # type: ignore[no-untyped-def]
        if self._meshes_for is not shape:
            work = shape.copy(mesh=False)  # meshing rewrites the triangulation: never on the shape the viewport shows
            self._meshes = tessellate_faces(work, tolerance=max(0.002 * self._diagonal(work), 1e-3), angular_tolerance=0.3)
            self._meshes_for = shape
        return self._meshes

    def _draw_setup(self) -> None:
        part = self.controller.part
        config = self.panel.config() if self.panel is not None else None
        if part is None or part.shape is None or config is None:
            self.display.clear_setup()
            return
        self.display.show_setup(part.shape, self._face_meshes(part.shape), config, self._diagonal(part.shape))

    def _study_changed(self) -> None:
        """A command changed the stored study (or anything else in the view state)."""
        if self.panel is None or not self.panel.isVisible():
            return
        self.panel.refresh()
        self._draw_setup()
        self._result_validity()

    def _model_changed(self) -> None:
        if self.panel is None or not self.panel.isVisible():
            return
        self._meshes_for = None
        self.panel.refresh()
        self._draw_setup()
        self._result_validity()

    def _result_validity(self) -> None:
        panel = self.panel
        if panel is None:
            return
        if self.display.plot_key == "mode":
            if panel.current_modal() is None:
                self.clear_plot()
                panel._fill_modes(None)
        elif panel.current_result() is None and self.display.plot_key is not None:
            self.clear_plot()
        elif self.display.plot_key is not None and self.display.units != self.units():
            panel.show_plot()  # the document's units changed: redraw legend and labels
        if self.display.plot_key != "mode":
            panel._update_summary()

    def units(self) -> ResultUnits:
        """Stress and length units of the open document (MPa / mm unless it works in inches or pounds)."""
        return result_units(units_of(self.controller.document))

    def show_result_plot(self, result: StudyResult, key: str, scale: float, markers: bool) -> None:
        self.display.clear_setup(render=False)  # the tints would hide the colours
        self.display.show_plot(result, key, scale, markers, self.units())
        self._deformation_scale = scale

    def show_mode_plot(self, shape: StudyResult, scale: float) -> None:
        self.display.clear_setup(render=False)
        self.display.show_plot(shape, "mode", scale, False, self.units())
        self._deformation_scale = scale

    # -- the probe: a click on the model shows the value there ------------------------------------------

    def set_probe(self, on: bool) -> None:
        picker = self.window.picker  # type: ignore[attr-defined]
        if on:
            picker.point_placer = self.probe_at
            self.window.statusBar().showMessage("探測：在模型表面點一下看數值", 5000)  # type: ignore[attr-defined]
        else:
            if picker.point_placer == self.probe_at:
                picker.point_placer = None
            self.display.clear_probe()

    def probe_at(self, _face: int, point: tuple[float, float, float]) -> bool:
        """Label the current plot's value at ``point`` (called by the picker with the face point under the click)."""
        panel = self.panel
        result = panel.current_result() if panel is not None else None
        if panel is None or result is None or self.display.plot_key in (None, "mode"):
            return False
        _title, kind, _deformed = PLOTS[self.display.plot_key]
        text = self.display.show_probe(result, np.asarray(point, dtype=float), kind, self._deformation_scale if self._deformed() else 0.0, self.units())
        panel.probe_label.setText(f"探測 {np.round(point, 2).tolist()}：{text}")
        return True

    def _deformed(self) -> bool:
        key = self.display.plot_key
        return key is not None and (PLOTS[key][2] or key == "disp")

    def clear_plot(self) -> None:
        had_plot = self.display.plot_key is not None
        self.display.clear_plot()
        if had_plot and self.panel is not None and self.panel.isVisible():
            self._draw_setup()

    def render_report_images(self, result: StudyResult, scale: float, width: int, height: int) -> dict[str, bytes]:
        """PNG bytes of the four result plots (the viewport shows each in turn)."""
        scene = self.window.viewport.scene  # type: ignore[attr-defined]
        options = ImageOptions(width, height, "gradient", 2)
        images: dict[str, bytes] = {}
        zoom = options.antialias  # the picture is drawn this many times larger, then averaged down: scale the text up
        for key in STRESS_PLOTS:
            self.display.show_plot(result, key, scale, True, self.units())
            shown = self.display.plot_props()
            self.display.set_text_scale(zoom * 1.25)
            try:
                pixels = render_image_array(scene, options, extra_actors=shown[0], extra_props=shown[1])
            finally:
                self.display.set_text_scale(1.0)
            images[key] = png_bytes(pixels[:, :, :3])
        return images
