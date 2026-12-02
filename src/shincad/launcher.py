"""Start-up sequence of the GUI: splash first, then the heavy modules stage by stage.

This module must stay light (no VTK, CadQuery or shincad.gui.scene at import
time): ``python -m shincad`` imports it before anything slow so that the splash
can appear immediately.  The slow imports run on a worker thread while the main
thread keeps the splash alive; the main window itself is built on the main
thread because widgets must live there.
"""

from __future__ import annotations

import sys
import threading
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field

from shincad import __version__

SETTINGS_ORGANIZATION = "ShinSoft"
SETTINGS_APPLICATION = "ShinCAD"
_POLL_MS = 30
_WINDOW_STEPS = 5

STAGE_UI = "載入介面元件…"
STAGE_VTK = "載入 3D 顯示核心（VTK）…"
STAGE_OCC = "載入幾何核心（OpenCASCADE）…"
STAGE_SOLVER = "載入草圖求解器…"
STAGE_PLUGINS = "載入特徵外掛…"
STAGE_WINDOW = "建立主視窗…"
STAGE_DONE = "完成"


@dataclass(frozen=True)
class Stage:
    """One start-up step: ``expected`` is only used to pace the bar between real reports."""

    label: str
    expected: float
    action: Callable[[], None]


def _load_vtk() -> None:
    from shincad.gui import vtk_api  # noqa: F401
    import vtkmodules.qt.QVTKRenderWindowInteractor  # noqa: F401


def _load_occ() -> None:
    import cadquery  # noqa: F401


def _load_solver() -> None:
    from python_solvespace import slvs  # noqa: F401


def _load_plugins() -> None:
    import shincad.app  # noqa: F401  (registers the sketch/extrude feature types)
    from shincad import _plugins

    _plugins.ensure_loaded()


def background_stages() -> list[Stage]:
    """Stages that only import modules, so they can run off the main thread."""
    return [
        Stage(STAGE_VTK, 3.5, _load_vtk),
        Stage(STAGE_OCC, 1.5, _load_occ),
        Stage(STAGE_SOLVER, 0.3, _load_solver),
        Stage(STAGE_PLUGINS, 1.0, _load_plugins),
    ]


_WINDOW_EXPECTED = 1.2


@dataclass
class _WorkerState:
    index: int = 0
    done: bool = False
    failure: tuple[str, BaseException, str] | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)


def describe_failure(stage: str, error: BaseException) -> str:
    """zh-TW text for the error box: the failed stage and a hint for the usual causes."""
    stage_name = stage.rstrip("…")
    text = f"在「{stage_name}」階段發生錯誤：\n{type(error).__name__}: {error}"
    if isinstance(error, ImportError):
        missing = getattr(error, "name", None) or str(error)
        text += f"\n\n找不到或無法載入模組「{missing}」，請確認已安裝專案相依套件（requirements.txt）。"
    return text


def show_error_box(stage: str, error: BaseException) -> None:
    from PySide6.QtWidgets import QMessageBox

    box = QMessageBox(QMessageBox.Icon.Critical, "ShinCAD 啟動失敗", describe_failure(stage, error))
    box.exec()


class Startup:
    """Runs the start-up stages behind a splash; ``run`` returns the shown main window or None."""

    def __init__(
        self,
        app,  # QApplication
        *,
        settings=None,  # QSettings | None
        stages: list[Stage] | None = None,
        report_error: Callable[[str, BaseException], None] | None = None,
        window_factory: Callable[..., object] | None = None,
    ) -> None:
        from shincad.gui.splash import StartupSplash

        self.app = app
        self.settings = settings
        self.stages = background_stages() if stages is None else stages
        self.report_error = report_error or show_error_box
        self.window_factory = window_factory
        self.splash = StartupSplash(__version__)
        total = sum(stage.expected for stage in self.stages) + _WINDOW_EXPECTED
        self._ranges: list[tuple[float, float]] = []
        done = 0.0
        for stage in self.stages:
            self._ranges.append((done / total, (done + stage.expected) / total))
            done += stage.expected
        self._window_range = (done / total, 0.98)
        self.failure: tuple[str, BaseException] | None = None

    def run(self) -> object | None:
        self.splash.start()
        self.app.processEvents()
        try:
            if not self._run_background():
                return None
            return self._build_window()
        finally:
            self.splash.finish()

    # -- stages ----------------------------------------------------------------------------

    def _enter(self, index: int) -> None:
        stage = self.stages[index]
        start, end = self._ranges[index]
        self.splash.begin_stage(stage.label, start, end, stage.expected)

    def _run_background(self) -> bool:
        from PySide6.QtCore import QEventLoop, QTimer

        if not self.stages:
            return True
        state = _WorkerState()

        def work() -> None:
            for index, stage in enumerate(self.stages):
                state.index = index
                try:
                    stage.action()
                except BaseException as exc:  # noqa: BLE001 - reported to the user with the stage name
                    state.failure = (stage.label, exc, traceback.format_exc())
                    break
            state.done = True

        loop = QEventLoop()
        timer = QTimer()
        timer.setInterval(_POLL_MS)
        shown = -1

        def poll() -> None:
            nonlocal shown
            index = min(state.index, len(self.stages) - 1)
            while shown < index:
                shown += 1
                self._enter(shown)
            if state.done:
                loop.quit()

        timer.timeout.connect(poll)
        thread = threading.Thread(target=work, name="shincad-startup", daemon=True)
        poll()
        thread.start()
        timer.start()
        loop.exec()
        timer.stop()
        thread.join()
        if state.failure is not None:
            label, error, trace = state.failure
            print(trace, file=sys.stderr, flush=True)
            self._fail(label, error)
            return False
        self.splash.set_fraction(self._window_range[0])
        return True

    def _build_window(self) -> object | None:
        start, end = self._window_range
        self.splash.begin_stage(STAGE_WINDOW, start, end, _WINDOW_EXPECTED)
        self.app.processEvents()
        step = 0

        def progress(text: str) -> None:
            nonlocal step
            step += 1
            self.splash.set_status(text)
            self.splash.set_fraction(start + (end - start) * min(step, _WINDOW_STEPS) / (_WINDOW_STEPS + 1))
            self.app.processEvents()

        try:
            factory = self.window_factory
            if factory is None:
                from shincad.gui.main_window import MainWindow

                factory = MainWindow
            window = factory(self.settings, progress=progress)
        except Exception as exc:  # noqa: BLE001
            print(traceback.format_exc(), file=sys.stderr, flush=True)
            self._fail(STAGE_WINDOW, exc)
            return None
        self.splash.set_status(STAGE_DONE)
        self.splash.set_fraction(1.0)
        window.show()  # type: ignore[attr-defined]
        self.app.processEvents()
        return window

    def _fail(self, stage: str, error: BaseException) -> None:
        self.failure = (stage, error)
        self.splash.finish()
        self.report_error(stage, error)


def main_gui(argv: list[str] | None = None) -> int:
    """Create the application, show the splash, build the window, run the event loop."""
    from PySide6.QtCore import QSettings, QTimer
    from PySide6.QtWidgets import QApplication

    from shincad.gui.qt_translation import install_qt_translations

    # Reusing an existing instance lets a caller set up the application first.
    app = QApplication.instance() or QApplication(argv or [])
    install_qt_translations(app)
    from shincad.gui.screen_hint import install_if_requested

    install_if_requested(app)
    startup = Startup(app, settings=QSettings(SETTINGS_ORGANIZATION, SETTINGS_APPLICATION))
    window = startup.run()
    if window is None:
        return 1
    from shincad.app import preload_llm_later

    preload_llm_later(QTimer)
    return app.exec()


def main(argv: list[str] | None = None) -> int:
    """Entry point of ``python -m shincad``: light options here, the rest in ``shincad.app``."""
    args = sys.argv[1:] if argv is None else argv
    if args:  # --selftest, --screenshot, --help or a mistake: no window, no splash
        from shincad.app import main as app_main

        return app_main(args)
    return main_gui(args)
