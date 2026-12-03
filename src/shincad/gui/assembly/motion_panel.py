"""動作研究 panel: play a motor (rotary or linear, with a speed profile), an angle / distance mate, or the keyframe timeline."""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Iterator

import numpy as np
from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from shincad.assembly import nested
from shincad.assembly.interference import check_shapes
from shincad.assembly.keyframes import INTERPOLATIONS, PROFILES, pose_at, profile_fraction
from shincad.assembly.motion_solve import MotionSolver
from shincad.assembly.motion import MotionError, MotionStudy
from shincad.assembly.problem import component_shapes, world_shape
from shincad.gui.assembly.controller import AssemblyController
from shincad.gui.assembly.display import AssemblyDisplay
from shincad.gui.assembly.motion_timeline import TimelineWidget
from shincad.gui.icons import icon

_logger = logging.getLogger("shincad.gui")
TICK_MS = 33
SLIDER_STEPS = 1000
TIMELINE = ("timeline", "")
REPEAT_MODES = {"once": "單次", "loop": "循環", "reciprocate": "往復"}


class MotionPanel(QWidget):
    """Bottom panel with the driver, its range, speed and profile, play / pause / stop, the keyframe timeline and 匯出動畫."""

    #: A short status text (shown in the status bar).
    message = Signal(str)
    #: Playing started / stopped.
    running_changed = Signal(bool)
    #: The user asked to export the animation (the window opens the dialog).
    export_requested = Signal()

    def __init__(self, controller: AssemblyController, display: AssemblyDisplay, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.display = display
        self._study: MotionStudy | None = None
        self._driver: tuple[str, str] | None = None  # ("motor" | "mate" | "timeline", id)
        self._tau = 0.0  # progress through the run, 0..1 of the time
        self._value = 0.0
        self._direction = 1.0
        self._playing = False
        self._last_tick = 0.0
        self._baseline: set[tuple[str, str]] = set()
        self._shapes: dict = {}
        self._poses_now: dict[str, np.ndarray] = {}
        self._solver: MotionSolver | None = None
        self._updating = False
        self.stopped_by_collision = False

        column = QVBoxLayout(self)
        column.setContentsMargins(8, 4, 8, 4)
        column.setSpacing(2)
        row = QHBoxLayout()
        column.addLayout(row)
        row.addWidget(QLabel("<b>動作研究</b>"))
        self.driver_combo = QComboBox()
        self.driver_combo.setMinimumWidth(180)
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
        self.repeat_combo = QComboBox()
        for key, label in REPEAT_MODES.items():
            self.repeat_combo.addItem(label, key)
        self.repeat_combo.setToolTip("播放到終點之後：單次＝停止、循環＝回到起點重播、往復＝倒著播回去")
        row.addWidget(self.repeat_combo)
        self.collision_check = QCheckBox("碰撞時停止")
        row.addWidget(self.collision_check)
        self.export_button = self._button("export_animation", "匯出動畫（PNG 序列或 GIF）")
        row.addWidget(self.export_button)

        # motor / mate settings
        self.motor_row = QWidget()
        mrow = QHBoxLayout(self.motor_row)
        mrow.setContentsMargins(0, 0, 0, 0)
        self.start_spin = self._spin("起點")
        self.end_spin = self._spin("終點")
        self.speed_spin = self._spin("速度（每秒）")
        self.speed_spin.setRange(0.1, 100000.0)
        for label, spin in (("起點", self.start_spin), ("終點", self.end_spin), ("速度/秒", self.speed_spin)):
            mrow.addWidget(QLabel(label))
            mrow.addWidget(spin)
        self.profile_combo = QComboBox()
        for key, label in PROFILES.items():
            self.profile_combo.addItem(label, key)
        self.profile_combo.setToolTip("速度曲線：等速、漸快、漸慢、漸入漸出（總時間 = 距離 ÷ 速度）")
        mrow.addWidget(QLabel("速度曲線"))
        mrow.addWidget(self.profile_combo)
        mrow.addStretch(1)
        column.addWidget(self.motor_row)

        # keyframe timeline
        self.timeline_row = QWidget()
        trow = QHBoxLayout(self.timeline_row)
        trow.setContentsMargins(0, 0, 0, 0)
        self.timeline = TimelineWidget()
        trow.addWidget(self.timeline, 1)
        self.add_key_button = self._button("keyframe", "在目前時間加入關鍵影格（記錄零組件現在的位置）")
        self.update_key_button = self._button("save", "用零組件現在的位置更新所選關鍵影格")
        self.delete_key_button = self._button("delete", "刪除所選關鍵影格")
        for button in (self.add_key_button, self.update_key_button, self.delete_key_button):
            trow.addWidget(button)
        trow.addWidget(QLabel("時間"))
        self.key_time_spin = QDoubleSpinBox()
        self.key_time_spin.setRange(0.0, 3600.0)
        self.key_time_spin.setDecimals(2)
        self.key_time_spin.setSuffix(" 秒")
        self.key_time_spin.setToolTip("所選關鍵影格的時間（按 Enter 套用）")
        trow.addWidget(self.key_time_spin)
        self.interp_combo = QComboBox()
        for key, label in INTERPOLATIONS.items():
            self.interp_combo.addItem(label, key)
        trow.addWidget(QLabel("插值"))
        trow.addWidget(self.interp_combo)
        self.solve_check = QCheckBox("解算結合")
        self.solve_check.setToolTip(
            "勾選後，位置有變動的零組件照關鍵影格走，其他零組件（連桿、滑塊…）由結合帶動。"
            "加入關鍵影格時若有選取零組件，就只記錄所選的（當驅動）；沒選取就記錄全部。"
        )
        trow.addWidget(self.solve_check)
        column.addWidget(self.timeline_row)
        self.timeline_row.hide()

        self.timer = QTimer(self)
        self.timer.setInterval(TICK_MS)
        self.timer.timeout.connect(self._on_tick)
        self.play_button.clicked.connect(self.play)
        self.pause_button.clicked.connect(self.pause)
        self.stop_button.clicked.connect(self.stop)
        self.export_button.clicked.connect(self.export_requested.emit)
        self.slider.valueChanged.connect(self._slider_moved)
        self.driver_combo.currentIndexChanged.connect(self._driver_changed)
        for spin in (self.start_spin, self.end_spin, self.speed_spin):
            spin.valueChanged.connect(self._range_changed)
        self.profile_combo.currentIndexChanged.connect(self._range_changed)
        self.timeline.time_changed.connect(self._timeline_scrubbed)
        self.timeline.key_selected.connect(self._key_selected)
        self.timeline.key_moved.connect(self.move_key)
        self.add_key_button.clicked.connect(lambda: self.add_key())
        self.update_key_button.clicked.connect(lambda: self.update_key())
        self.delete_key_button.clicked.connect(lambda: self.delete_key())
        self.key_time_spin.editingFinished.connect(self._key_time_edited)
        self.interp_combo.currentIndexChanged.connect(self._interpolation_changed)
        self.solve_check.toggled.connect(self._solve_toggled)
        controller.changed.connect(self._assembly_changed)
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
        """List the motors, the angle / distance mates and the timeline; keep the choice when it still exists."""
        if self._playing:
            return
        assembly = self.controller.assembly
        keep = self._driver
        self._updating = True
        self.driver_combo.clear()
        for motor in assembly.motors:
            what = "線性馬達" if motor.kind == "linear" else "旋轉馬達"
            self.driver_combo.addItem(f"{motor.name}（{what}）", ("motor", motor.id))
        for mate in assembly.mates:
            if mate.type in ("angle", "distance") and not mate.suppressed:
                self.driver_combo.addItem(f"{mate.name}（{'角度' if mate.type == 'angle' else '距離'}結合）", ("mate", mate.id))
        count = len(assembly.timeline.keys)
        self.driver_combo.addItem(f"關鍵影格時間軸（{count} 個）", TIMELINE)
        index = next((i for i in range(self.driver_combo.count()) if self.driver_combo.itemData(i) == keep), 0)
        self.driver_combo.setCurrentIndex(index)
        self._updating = False
        chosen = tuple(self.driver_combo.currentData()) if self.driver_combo.currentData() else None
        if chosen == TIMELINE and self._driver == TIMELINE:
            self._after_timeline_edit()  # keys changed: the play head keeps its time
        else:
            self._driver_changed()
        self._enable_controls()

    def _enable_controls(self) -> None:
        ready = self._driver is not None and (self._driver != TIMELINE or len(self.controller.assembly.timeline.keys) >= 2)
        for widget in (self.play_button, self.pause_button, self.stop_button, self.slider, self.export_button):
            widget.setEnabled(ready)

    @property
    def driver(self) -> tuple[str, str] | None:
        return self._driver

    def select_driver(self, kind: str, driver_id: str) -> bool:
        for i in range(self.driver_combo.count()):
            if self.driver_combo.itemData(i) == (kind, driver_id):
                self.driver_combo.setCurrentIndex(i)
                return True
        return False

    @property
    def is_timeline(self) -> bool:
        return self._driver == TIMELINE

    def _driver_changed(self, *_args: object) -> None:
        if self._updating:
            return
        self.stop()
        data = self.driver_combo.currentData()
        self._driver = tuple(data) if data else None  # type: ignore[assignment]
        is_timeline = self._driver == TIMELINE
        self.motor_row.setVisible(not is_timeline)
        self.timeline_row.setVisible(is_timeline)
        self._updating = True
        try:
            if self._driver is not None and not is_timeline:
                kind, driver_id = self._driver
                assembly = self.controller.assembly
                if kind == "motor":
                    motor = assembly.motor(driver_id)
                    self.start_spin.setValue(motor.start)
                    self.end_spin.setValue(motor.end)
                    self.speed_spin.setValue(motor.speed)
                    self.profile_combo.setCurrentIndex(max(self.profile_combo.findData(motor.profile), 0))
                else:
                    mate = assembly.mate(driver_id)
                    self.start_spin.setValue(mate.value)
                    self.end_spin.setValue(mate.value + (90.0 if mate.type == "angle" else 40.0))
                    self.speed_spin.setValue(60.0 if mate.type == "angle" else 20.0)
                    self.profile_combo.setCurrentIndex(0)
        finally:
            self._updating = False
        self._refresh_timeline_widgets()
        self._show_progress(0.0)
        self._enable_controls()

    def _range_changed(self, *_args: object) -> None:
        if self._updating or self._playing:
            return
        self._show_progress(self._tau)

    # -- progress, values and durations ------------------------------------------------------------

    @property
    def duration(self) -> float:
        """Seconds one run takes: distance / speed for a motor or mate, the last key time for the timeline."""
        if self._driver is None:
            return 0.0
        if self._driver == TIMELINE:
            return self.controller.assembly.timeline.duration
        return abs(self.end_spin.value() - self.start_spin.value()) / max(self.speed_spin.value(), 1e-9)

    def profile(self) -> str:
        return "constant" if self._driver is None or self._driver[0] != "motor" else str(self.profile_combo.currentData() or "constant")

    def value_at(self, tau: float) -> float:
        """Driver value at progress ``tau`` (degrees, mm, or seconds on the timeline)."""
        if self._driver == TIMELINE:
            return tau * self.duration
        start, end = self.start_spin.value(), self.end_spin.value()
        return start + (end - start) * profile_fraction(self.profile(), tau)

    def unit(self) -> str:
        if self._driver == TIMELINE:
            return " 秒"
        if self._driver and self._driver[0] == "motor":
            return " mm" if self.controller.assembly.motor(self._driver[1]).kind == "linear" else "°"
        if self._driver and self._driver[0] == "mate" and self.controller.assembly.mate(self._driver[1]).type == "distance":
            return " mm"
        return "°"

    @property
    def playing(self) -> bool:
        return self._playing

    @property
    def value(self) -> float:
        return self._value

    @property
    def progress(self) -> float:
        return self._tau

    def _show_progress(self, tau: float) -> None:
        """Slider, value label and the timeline's play head for progress ``tau`` (no solving)."""
        self._tau = min(max(tau, 0.0), 1.0)
        self._value = self.value_at(self._tau) if self._driver is not None else 0.0
        self._updating = True
        try:
            self.slider.setValue(int(round(self._tau * SLIDER_STEPS)))
        finally:
            self._updating = False
        self.value_label.setText(f"{self._value:.1f}{self.unit()}")
        if self._driver == TIMELINE:
            self.timeline.set_time(self._value)

    # -- playing -----------------------------------------------------------------------------------

    def _begin_study(self) -> bool:
        if self._driver is None:
            return False
        kind, driver_id = self._driver
        assembly = self.controller.assembly
        if kind != "timeline":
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
            self._poses_now = study.current()
        else:
            if len(assembly.timeline.keys) < 2:
                self.message.emit("時間軸至少要兩個關鍵影格才能播放")
                return False
            self._study = None
            self._solver = None
            self._poses_now = self._timeline_poses(0.0)
        shapes, _ = component_shapes(assembly)
        self._shapes = shapes
        self._baseline = self._interfering_pairs(self._poses_now) if self.collision_check.isChecked() else set()
        return True

    @property
    def ready(self) -> bool:
        return self._study is not None or (self.is_timeline and bool(self._poses_now))

    def _timeline_poses(self, seconds: float) -> dict[str, np.ndarray]:
        """The stored poses of every component, those named by keys replaced by the interpolated ones
        (with 解算結合: the keyed components drive and the mates move the rest)."""
        assembly = self.controller.assembly
        poses = nested.stored_poses(assembly)
        if assembly.timeline.solve_mates:
            solver = self._timeline_solver()
            if solver is not None:
                before = len(solver.unsatisfied)
                poses.update(solver.solve_at(seconds))
                if len(solver.unsatisfied) > before:
                    self.message.emit("關鍵影格與結合無法同時成立，已取最接近的位置")
                return poses
        poses.update(pose_at(assembly.timeline, seconds))
        return poses

    def _timeline_solver(self) -> MotionSolver | None:
        if self._solver is None:
            try:
                self._solver = MotionSolver(self.controller.assembly)
            except MotionError as exc:
                self.message.emit(str(exc))
                return None
        return self._solver

    def _assembly_changed(self) -> None:
        self._solver = None  # keys, mates or poses changed: start the solve again from the stored poses
        self.refresh_drivers()

    def _solve_toggled(self, on: bool) -> None:
        if self._updating:
            return
        self.controller.execute("motion_settings_set", {"solve_mates": on})

    def _key_poses(self) -> dict[str, list[float]]:
        """The poses a new key records: the selected components with 解算結合 (they are the drivers), else all."""
        poses = self.current_poses()
        if self.controller.assembly.timeline.solve_mates:
            window = self.window()
            selection = getattr(window, "selection", None)
            chosen = {p.key for p in selection.items() if p.key} if selection is not None else set()
            if chosen & set(poses):
                poses = {cid: pose for cid, pose in poses.items() if cid in chosen}
        return {cid: np.asarray(p).reshape(-1).tolist() for cid, p in poses.items()}

    def play(self) -> bool:
        """Start (or resume) playing from the current position; False when it cannot start."""
        if self._playing:
            return True
        if not self.ready and not self._begin_study():
            return False
        if self._tau >= 1.0 - 1e-9 and self._direction > 0:
            self._seek(0.0)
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
        self._poses_now = {}
        self._baseline = set()
        self._direction = 1.0
        self.display.set_poses(nested.stored_poses(self.controller.assembly))
        self._show_progress(0.0)
        if was_playing:
            self.running_changed.emit(False)

    def _on_tick(self) -> None:
        now = time.monotonic()
        dt = min(now - self._last_tick, 0.2)
        self._last_tick = now
        self.step(dt)

    def step(self, dt: float) -> None:
        """Advance the study by ``dt`` seconds (the timer calls this; tests call it directly)."""
        if not self._playing or not self.ready:
            return
        total = self.duration
        tau = self._tau + self._direction * (dt / total if total > 1e-9 else 1.0)
        finished = (self._direction > 0 and tau >= 1.0 - 1e-12) or (self._direction < 0 and tau <= 1e-12)
        tau = min(max(tau, 0.0), 1.0)
        if not self._seek(tau):
            return
        if self.collision_check.isChecked() and self._collided():
            self.stopped_by_collision = True
            self.pause()
            self.message.emit("碰撞：零組件互相干涉，動作已停止")
            return
        if not finished:
            return
        mode = self.repeat_combo.currentData()
        if mode == "reciprocate":
            self._direction = -self._direction
        elif mode == "loop":
            self._direction = 1.0
            if self._seek(0.0) is False:
                return
        else:
            self.pause()
            self._direction = 1.0

    def _seek(self, tau: float) -> bool:
        """Show the mechanism at progress ``tau``; on a jam the study pauses with a message."""
        if not self.ready and not self._begin_study():
            return False
        value = self.value_at(tau)
        if self.is_timeline:
            poses = self._timeline_poses(value)
        else:
            assert self._study is not None
            try:
                poses = self._study.step_to(value).poses
            except MotionError as exc:
                self.pause()
                self.message.emit(str(exc))
                return False
        self._poses_now = poses
        self.display.set_poses(poses)
        self._show_progress(tau)
        return True

    def _slider_moved(self, position: int) -> None:
        if self._updating or self._driver is None:
            return
        if self._playing:
            self.pause()
        self._seek(position / SLIDER_STEPS)

    def seek_time(self, seconds: float) -> bool:
        """Move to ``seconds`` of the timeline (clamped); for the timeline driver only."""
        total = self.duration
        return self._seek(0.0 if total < 1e-9 else min(max(seconds / total, 0.0), 1.0))

    # -- collisions --------------------------------------------------------------------------------

    def _interfering_pairs(self, poses: dict) -> set[tuple[str, str]]:
        placed = {
            cid: world_shape(shape, poses[cid])
            for cid, shape in self._shapes.items()
            if shape is not None and cid in poses
        }
        return {(f.first, f.second) for f in check_shapes(placed)}

    def _collided(self) -> bool:
        if not self._poses_now:
            return False
        return bool(self._interfering_pairs(self._poses_now) - self._baseline)

    # -- the keyframe timeline -----------------------------------------------------------------------

    def _refresh_timeline_widgets(self) -> None:
        timeline = self.controller.assembly.timeline
        self.timeline.set_keys([(k.id, k.time, k.name) for k in timeline.sorted_keys()], timeline.duration)
        self._updating = True
        try:
            self.interp_combo.setCurrentIndex(max(self.interp_combo.findData(timeline.interpolation), 0))
            self.solve_check.setChecked(timeline.solve_mates)
        finally:
            self._updating = False
        self._key_selected(self.timeline.selected or "")

    def _after_timeline_edit(self) -> None:
        """Keys changed: the duration changes, the play head keeps its time."""
        seconds = self._value
        self._refresh_timeline_widgets()
        total = self.duration
        self._show_progress(min(seconds / total, 1.0) if total > 1e-9 else 0.0)

    def _key_selected(self, key_id: str) -> None:
        keys = {k.id: k for k in self.controller.assembly.timeline.keys}
        key = keys.get(key_id)
        self.timeline.select(key_id if key else None)
        has = key is not None
        self.update_key_button.setEnabled(has)
        self.delete_key_button.setEnabled(has)
        self.key_time_spin.setEnabled(has)
        if has:
            self._updating = True
            try:
                self.key_time_spin.setValue(key.time)
            finally:
                self._updating = False

    def _timeline_scrubbed(self, seconds: float) -> None:
        if self._playing:
            self.pause()
        if self.duration < 1e-9:
            self._show_progress(0.0)
            return
        self.seek_time(min(seconds, self.duration))

    @property
    def selected_key(self) -> str | None:
        return self.timeline.selected

    def current_poses(self) -> dict[str, np.ndarray]:
        """What the viewport shows now (a key records this)."""
        return self.display.poses()

    def add_key(self, seconds: float | None = None, name: str = "") -> str | None:
        """Record the components' present positions as a key at ``seconds`` (default: the play head, or after the last key)."""
        timeline = self.controller.assembly.timeline
        if seconds is None:
            seconds = self._value if self.is_timeline else 0.0
            if any(abs(k.time - seconds) < 1e-6 for k in timeline.keys):
                seconds = timeline.duration + 1.0
        poses = self._key_poses()
        result = self.controller.execute("motion_key_add", {"time": seconds, "poses": poses, "name": name})
        if not result.ok:
            return None
        self._refresh_timeline_widgets()
        self.timeline.select(result.data["key_id"])
        self._key_selected(result.data["key_id"])
        return result.data["key_id"]

    def update_key(self, key_id: str | None = None) -> bool:
        key_id = key_id or self.timeline.selected
        if key_id is None:
            return False
        poses = self._key_poses()
        return self.controller.execute("motion_key_update", {"key_id": key_id, "poses": poses}).ok

    def delete_key(self, key_id: str | None = None) -> bool:
        key_id = key_id or self.timeline.selected
        if key_id is None:
            return False
        return self.controller.execute("motion_key_delete", {"key_id": key_id}).ok

    def move_key(self, key_id: str, seconds: float) -> bool:
        ok = self.controller.execute("motion_key_edit", {"key_id": key_id, "time": seconds}).ok
        self._refresh_timeline_widgets()
        return ok

    def _key_time_edited(self) -> None:
        key_id = self.timeline.selected
        if self._updating or key_id is None:
            return
        self.move_key(key_id, self.key_time_spin.value())

    def _interpolation_changed(self, *_args: object) -> None:
        if self._updating:
            return
        self.controller.execute("motion_settings_set", {"interpolation": self.interp_combo.currentData()})

    # -- 匯出動畫 --------------------------------------------------------------------------------------

    def animation_frames(self, count: int) -> Iterator[dict[str, np.ndarray]]:
        """The poses of ``count`` evenly spaced instants of one run (own study; the live display is not touched)."""
        if self._driver is None or count < 1:
            return
        assembly = self.controller.assembly
        study = None
        if not self.is_timeline:
            kind, driver_id = self._driver
            study = MotionStudy(assembly)
            if kind == "motor":
                study.drive_motor(assembly.motor(driver_id))
            else:
                study.drive_mate(driver_id)
        for i in range(count):
            tau = 0.0 if count == 1 else i / (count - 1)
            value = self.value_at(tau)
            if study is None:
                yield self._timeline_poses(value)
            else:
                yield study.step_to(value).poses
