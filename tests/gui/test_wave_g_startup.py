"""Wave G: start-up splash, staged start-up, busy indicator."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from shincad.core import document as document_module
from shincad.gui.busy import BusyIndicator
from shincad.gui.splash import StartupSplash
from shincad.launcher import Stage, Startup, describe_failure

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_splash_bar_never_goes_back_and_creeps(app):
    splash = StartupSplash("1.2.3")
    splash.begin_stage("載入介面元件…", 0.0, 0.5, expected_seconds=0.1)
    assert splash.status_text == "載入介面元件…"
    time.sleep(0.15)
    splash.tick()
    first = splash.fraction
    assert 0.0 < first < 0.5
    splash.begin_stage("下一步", 0.0, 0.8, 0.1)  # start below the current value: no step back
    assert splash.fraction >= first
    time.sleep(0.1)
    splash.tick()
    assert splash.fraction > first
    splash.set_fraction(0.1)
    assert splash.fraction >= first
    splash.set_fraction(5)
    assert splash.fraction == 1.0


def test_splash_shows_and_draws(app):
    splash = StartupSplash("0.1.0")
    splash.start()
    try:
        splash.begin_stage("載入幾何核心（OpenCASCADE）…", 0.2, 0.6, 1.0)
        image = splash.grab().toImage()
        assert image.width() == splash.width() > 0
        assert splash.isVisible()
    finally:
        splash.finish()
    assert not splash.isVisible()


def _factory_recording(calls):
    class Window:
        shown = False

        def show(self):
            self.shown = True

    def factory(settings, progress=None):
        for text in ("a", "b", "c"):
            progress(text)
            calls.append(text)
        return Window()

    return factory


def test_startup_runs_stages_in_order_and_shows_the_window(app):
    order = []
    stages = [
        Stage("第一階段…", 0.1, lambda: (time.sleep(0.12), order.append(1))),
        Stage("第二階段…", 0.1, lambda: order.append(2)),
    ]
    seen = []
    calls = []
    startup = Startup(app, stages=stages, window_factory=_factory_recording(calls))
    original = startup.splash.begin_stage

    def spy(text, *a, **k):
        seen.append((text, startup.splash.fraction))
        original(text, *a, **k)

    startup.splash.begin_stage = spy
    window = startup.run()
    assert window is not None and window.shown
    assert order == [1, 2] and calls == ["a", "b", "c"]
    assert [t for t, _ in seen] == ["第一階段…", "第二階段…", "建立主視窗…"]
    fractions = [f for _, f in seen]
    assert fractions == sorted(fractions)
    assert startup.splash.fraction == 1.0
    assert not startup.splash.isVisible()


def test_startup_failure_names_the_stage_and_the_missing_module(app):
    reported = []

    def broken():
        raise ModuleNotFoundError("No module named 'python_solvespace'", name="python_solvespace")

    stages = [Stage("載入草圖求解器…", 0.1, broken), Stage("後面的", 0.1, lambda: pytest.fail("not reached"))]
    startup = Startup(app, stages=stages, report_error=lambda stage, err: reported.append((stage, err)))
    assert startup.run() is None
    assert reported and reported[0][0] == "載入草圖求解器…"
    text = describe_failure(*reported[0])
    assert "載入草圖求解器" in text and "python_solvespace" in text
    assert not startup.splash.isVisible()


def test_window_construction_failure_is_reported(app):
    reported = []

    def factory(settings, progress=None):
        raise RuntimeError("boom")

    startup = Startup(app, stages=[], window_factory=factory, report_error=lambda s, e: reported.append(s))
    assert startup.run() is None
    assert reported == ["建立主視窗…"]


def test_launcher_import_stays_light():
    code = textwrap.dedent(
        """
        import sys
        import shincad.launcher, shincad.gui.splash
        heavy = [m for m in ("vtk", "cadquery", "shincad.gui.scene", "shincad.sketch", "python_solvespace")
                 if m in sys.modules]
        print("HEAVY", heavy)
        """
    )
    out = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
    )
    assert out.returncode == 0, out.stderr
    assert "HEAVY []" in out.stdout


def test_main_window_reports_start_up_steps(app, tmp_path):
    from shincad.gui.main_window import MainWindow

    steps = []
    window = MainWindow(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat), progress=steps.append)
    try:
        assert len(steps) >= 4 and all(isinstance(s, str) and s for s in steps)
    finally:
        window.close()


# -- busy indicator ------------------------------------------------------------------------


def test_busy_bar_only_after_half_a_second(app):
    shown = []
    hidden = []
    busy = BusyIndicator(lambda t, v, n: shown.append((t, v, n)), lambda: hidden.append(1), wait_cursor=False)
    with busy.guard():
        assert document_module.rebuild_progress is not None
        document_module.rebuild_progress(0, 3, "草圖1")
        assert shown == []
        time.sleep(0.55)
        document_module.rebuild_progress(1, 3, "伸長填料1")
        assert busy.visible and "重新計算中…" in shown[-1][0] and shown[-1][1:] == (1, 3)
    assert hidden == [1] and not busy.visible
    assert document_module.rebuild_progress is None
    # the next operation shows it at once because the previous one was slow
    with busy.guard():
        assert busy.visible
    assert busy.shown_count == 2


def test_busy_wait_cursor_is_restored(app):
    busy = BusyIndicator()
    assert QApplication.overrideCursor() is None
    with busy.guard():
        assert QApplication.overrideCursor() is not None
        with busy.guard():  # nested guards (execute inside execute_checked)
            pass
        assert QApplication.overrideCursor() is not None
    assert QApplication.overrideCursor() is None


def test_controller_rebuild_goes_through_the_busy_indicator(app):
    from shincad.gui.document_controller import DocumentController

    controller = DocumentController()
    depths = []
    original = controller.busy.begin
    controller.busy.begin = lambda: (depths.append(1), original())[1]
    controller.rebuild()
    controller.execute("feature_add", {"type": "box", "params": {"length": 10, "width": 10, "height": 10}})
    assert len(depths) >= 2
    assert not controller.busy.active
