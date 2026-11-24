"""Tests for the application entry point."""

from __future__ import annotations

from shincad.app import main


def test_screenshot_flag(tmp_path):
    path = tmp_path / "a.png"
    assert not path.exists()
    rc = main(["--screenshot", str(path)])
    assert rc == 0
    assert path.exists()
    assert path.stat().st_size > 0
