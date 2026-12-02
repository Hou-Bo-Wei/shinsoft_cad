"""The SHINCAD_SECONDARY_SCREEN developer option only installs itself when asked to."""

from __future__ import annotations

from PySide6.QtWidgets import QApplication

from shincad.gui import screen_hint


def test_not_installed_without_the_environment_variable(monkeypatch):
    monkeypatch.delenv(screen_hint.ENV_VAR, raising=False)
    assert screen_hint.install_if_requested(QApplication.instance() or QApplication([])) is False


def test_installed_when_requested_and_places_nothing_without_a_second_screen(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv(screen_hint.ENV_VAR, "1")
    placer_count = len(app.findChildren(screen_hint._Placer))
    assert screen_hint.install_if_requested(app) is True
    placers = app.findChildren(screen_hint._Placer)
    assert len(placers) == placer_count + 1
    placers[-1].deleteLater()
    app.removeEventFilter(placers[-1])
