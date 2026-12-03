"""動作研究 panel: pick a driver (a rotary motor or an angle/distance mate), play it on a timeline."""

from __future__ import annotations

import logging
import time

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QSlider,
    QToolButton,
    QWidget,
)

from shincad.assembly import nested
from shincad.assembly import poses as P
from shincad.assembly.interference import check_shapes
from shincad.assembly.motion import MotionError, MotionStudy
from shincad.assembly.problem import component_shapes, world_shape
from shincad.gui.assembly.controller import AssemblyController
from shincad.gui.assembly.display import AssemblyDisplay
from shincad.gui.icons import icon

_logger = logging.getLogger("shincad.gui")
TICK_MS = 33
SLIDER_STEPS = 1000


class MotionPanel(QWidget):
    """Bottom panel with the driver, its range and speed, and play / pause / stop."""

    #: A short status text (shown in the status bar).
    message = Signal(str)
    #: Playing started / stopped.
    running_changed = Signal(bool)

    def __init__(self, controller: AssemblyController, display: AssemblyDisplay, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.display = display
        self._study: MotionStudy | None = None
        self._driver: tuple[str, str] | None = None  # ("motor" | "mate", id)
        self._value = 0.0
        self._direction = 1.0
        self._playing = False
        self._last_tick = 0.0
        self._baseline: set[tuple[str, str]] = set()
        self._shapes: dict = {}
        self._updating = False
        self.stopped_by_collision = False

        row = QHBoxLayout(self)
        row.setContentsMargins(8, 4, 8, 4)
        row.addWidget(QLabel("<b>動作研究</b>"))
        self.driver_combo = QComboBox()
        self.driver_combo.setMinimumWidth(160)
        row.addWidget(self.driver_combo)
        self.play_button = self._button("play", "播放")
        self.pause_button = self._button("pause", "暫停")
        self.stop_button = self._button("stop", "停止並回到起點")
        for button in (self.play_button, self.pause_button, self.stop_button):
            row.addWidget(button)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, SLIDER_STEPS)
        self.slider.setMinimumWidth(180)
        row.addWidget(self.slider, 1)
        self.value_label = QLabel("0.0")
        self.value_label.setMinimumWidth(70)
        row.addWidget(self.value_label)
        self.start_spin = self._spin("起點")
        self.end_spin = self._spin("終點")
        self.speed_spin = self._spin("速度（每秒）")
        self.speed_spin.setRange(0.1, 100000.0)
        for label, spin in (("起點", self.start_spin), ("終點", self.end_spin), ("速度/秒", self.speed_spin)):
            row.addWidget(QLabel(label))
            row.addWidget(spin)
        self.loop_check = QCheckBox("循環")
        self.collision_check = QCheckBox("碰撞時停止")
        row.addWidget(self.loop_check)
        row.addWidget(self.collision_check)

        self.timer = QTimer(self)
        self.timer.setInterval(TICK_MS)
        self.timer.timeout.connect(self._on_tick)
        self.play_button.clicked.connect(self.play)
        self.pause_button.clicked.connect(self.pause)
        self.stop_button.clicked.connect(self.stop)
        self.slider.valueChanged.connect(self._slider_moved)
        self.driver_combo.currentIndexChanged.connect(self._driver_changed)
        for spin in (self.start_spin, self.end_spin, self.speed_spin):
            spin.valueChanged.connect(self._range_changed)
        controller.changed.connect(self.refresh_drivers)
        self.refresh_drivers()

    @staticmethod
    def _button(icon_name: str, tip: str) -> QToolButton:
        button = QToolButton()
        button.setIcon(icon(icon_name))
        button.setIconSize(QSize(22, 22))
        button.setToolTip(tip)
        return button

    @staticmethod
    def _spin(tip: str) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(-100000.0, 100000.0)
        spin.setDecimals(1)
        spin.setToolTip(tip)
        spin.setMaximumWidth(86)
        return spin

    # -- drivers ---------------------------------------------------------------------------------

    def refresh_drivers(self) -> None:
        """List the motors and the angle / distance mates; keep the choice when it still exists."""
        if self._playing:
            return
        assembly = self.controller.assembly
        keep = self._driver
        self._updating = True
        self.driver_combo.clear()
        for motor in assembly.motors:
            self.driver_combo.addItem(f"{motor.name}（旋轉馬達）", ("motor", motor.id))
        for mate in assembly.mates:
            if mate.type in ("angle", "distance") and not mate.suppressed:
                self.driver_combo.addItem(f"{mate.name}（{'角度' if mate.type == 'angle' else '距離'}結合）", ("mate", mate.id))
        index = next((i for i in range(self.driver_combo.count()) if self.driver_combo.itemData(i) == keep), 0)
        if self.driver_combo.count():
            self.driver_combo.setCurrentIndex(index)
        self._updating = False
        self._driver_changed()
        has_driver = self.driver_combo.count() > 0
        for widget in (self.play_button, self.pause_button, self.stop_button, self.slider):
            widget.setEnabled(has_driver)

    @property
    def driver(self) -> tuple[str, str] | None:
        return self._driver

    def select_driver(self, kind: str, driver_id: str) -> bool:
        for i in range(self.driver_combo.count()):
            if self.driver_combo.itemData(i) == (kind, driver_id):
                self.driver_combo.setCurrentIndex(i)
                return True
        return False

    def _driver_changed(self, *_args: object) -> None:
        if self._updating:
            return
        self.stop()
        data = self.driver_combo.currentData()
        self._driver = tuple(data) if data else None  # type: ignore[assignment]
        self._updating = True
        try:
            if self._driver is not None:
                kind, driver_id = self._driver
                assembly = self.controller.assembly
                if kind == "motor":
                    motor = assembly.motor(driver_id)
                    self.start_spin.setValue(motor.start)
                    self.end_spin.setValue(motor.end)
                    self.speed_spin.setValue(motor.speed)
                else:
                    mate = assembly.mate(driver_id)
                    self.start_spin.setValue(mate.value)
                    self.end_spin.setValue(mate.value + (90.0 if mate.type == "angle" else 40.0))
                    self.speed_spin.setValue(60.0 if mate.type == "angle" else 20.0)
        finally:
            self._updating = False
        self._set_value(self.start_spin.value())

    def _range_changed(self, *_args: object) -> None:
        if self._updating or self._playing:
            return
        self._set_value(max(min(self._value, max(self.start_spin.value(), self.end_spin.value())), min(self.start_spin.value(), self.end_spin.value())))

    # -- playing -----------------------------------------------------------------------------------

    @property
    def playing(self) -> bool:
        return self._playing

    @property
    def value(self) -> float:
        return self._value

    def _begin_study(self) -> bool:
        if self._driver is None:
            return False
        kind, driver_id = self._driver
        assembly = self.controller.assembly
        try:
            study = MotionStudy(assembly)
            if kind == "motor":
                study.drive_motor(assembly.motor(driver_id))
            else:
                study.drive_mate(driver_id)
        except MotionError as exc:
            self.message.emit(str(exc))
            return False
        self._study = study
        shapes, _ = component_shapes(assembly)
        self._shapes = shapes
        self._baseline = self._interfering_pairs(study.current()) if self.collision_check.isChecked() else set()
        return True

    def play(self) -> bool:
        """Start (or resume) playing from the current position; False when it cannot start."""
        if self._playing:
            return True
        if self._study is None and not self._begin_study():
            return False
        low, high = sorted((self.start_spin.value(), self.end_spin.value()))
        if self._value >= high - 1e-9 and self._direction > 0:
            self._seek(self.start_spin.value())
        self.stopped_by_collision = False
        self._playing = True
        self._last_tick = time.monotonic()
        self.timer.start()
        self.running_changed.emit(True)
        return True

    def pause(self) -> None:
        if self._playing:
            self._playing = False
            self.timer.stop()
            self.running_changed.emit(False)

    def stop(self) -> None:
        """Stop and show the assembly as it was before the study."""
        was_playing = self._playing
        self._playing = False
        self.timer.stop()
        self._study = None
        self._baseline = set()
        self.display.set_poses(nested.stored_poses(self.controller.assembly))
        self._set_value(self.start_spin.value() if self.driver_combo.count() else 0.0)
        if was_playing:
            self.running_changed.emit(False)

    def _on_tick(self) -> None:
        now = time.monotonic()
        dt = min(now - self._last_tick, 0.2)
        self._last_tick = now
        self.step(dt)

    def step(self, dt: float) -> None:
        """Advance the study by ``dt`` seconds (the timer calls this; tests call it directly)."""
        if not self._playing or self._study is None:
            return
        start, end = self.start_spin.value(), self.end_spin.value()
        sign = 1.0 if end >= start else -1.0
        value = self._value + sign * self._direction * self.speed_spin.value() * dt
        finished = False
        low, high = sorted((start, end))
        if value >= high or value <= low:
            value = min(max(value, low), high)
            finished = True
        if not self._seek(value):
            return
        if self.collision_check.isChecked() and self._collided():
            self.stopped_by_collision = True
            self.pause()
            self.message.emit("碰撞：零組件互相干涉，動作已停止")
            return
        if finished:
            if self.loop_check.isChecked():
                self._direction = -self._direction
            else:
                self.pause()
                self._direction = 1.0

    def _seek(self, value: float) -> bool:
        """Show the mechanism at driver ``value``; on a jam the study pauses with a message."""
        if self._study is None and not self._begin_study():
            return False
        assert self._study is not None
        try:
            frame = self._study.step_to(value)
        except MotionError as exc:
            self.pause()
            self.message.emit(str(exc))
            return False
        self.display.set_poses(frame.poses)
        self._set_value(value)
        return True

    def _set_value(self, value: float) -> None:
        self._value = value
        low, high = sorted((self.start_spin.value(), self.end_spin.value()))
        self._updating = True
        try:
            fraction = 0.0 if high - low < 1e-9 else (value - low) / (high - low)
            self.slider.setValue(int(round(fraction * SLIDER_STEPS)))
        finally:
            self._updating = False
        unit = "°"
        if self._driver and self._driver[0] == "mate" and self.controller.assembly.mate(self._driver[1]).type == "distance":
            unit = " mm"
        self.value_label.setText(f"{value:.1f}{unit}")

    def _slider_moved(self, position: int) -> None:
        if self._updating or self._driver is None:
            return
        low, high = sorted((self.start_spin.value(), self.end_spin.value()))
        value = low + (high - low) * position / SLIDER_STEPS
        was_playing = self._playing
        if was_playing:
            self.pause()
        self._seek(value)

    # -- collisions --------------------------------------------------------------------------------

    def _interfering_pairs(self, poses: dict) -> set[tuple[str, str]]:
        placed = {
            cid: world_shape(shape, poses[cid])
            for cid, shape in self._shapes.items()
            if shape is not None and cid in poses
        }
        return {(f.first, f.second) for f in check_shapes(placed)}

    def _collided(self) -> bool:
        if self._study is None:
            return False
        return bool(self._interfering_pairs(self._study.current()) - self._baseline)
