"""Tests for the --selftest flag."""

from __future__ import annotations

from shincad.app import main


def test_selftest_returns_zero(capsys):
    assert main(["--selftest"]) == 0
    out = capsys.readouterr().out
    for name in ("kernel", "mesh", "export", "qt", "vtk", "solvespace", "ezdxf", "providers", "part", "assembly", "drawing", "routing", "claude_sdk", "gui_modules"):
        assert f"[ok] {name}" in out
    assert "SELFTEST OK" in out


def test_selftest_failure_path(capsys, monkeypatch):
    # One check raising must not stop the remaining checks.
    def broken_kernel() -> None:
        raise RuntimeError("kernel exploded")

    monkeypatch.setattr(
        "shincad.app._selftest_checks",
        lambda: [
            ("kernel", broken_kernel),
            ("mesh", lambda: None),
            ("export", lambda: None),
            ("qt", lambda: None),
            ("vtk", lambda: None),
            ("solvespace", lambda: None),
            ("ezdxf", lambda: None),
        ],
    )
    assert main(["--selftest"]) == 1
    out = capsys.readouterr().out
    for name in ("mesh", "export", "qt", "vtk", "solvespace", "ezdxf"):
        assert f"[ok] {name}" in out
    assert "[FAIL] kernel: kernel exploded" in out
    assert "SELFTEST FAIL" in out
    assert "SELFTEST OK" not in out
