"""Importing the llm package must stay cheap."""

from __future__ import annotations

import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"


def test_importing_llm_loads_no_heavy_modules() -> None:
    code = (
        "import sys\n"
        f"sys.path.insert(0, {str(SRC)!r})\n"
        "import shincad.llm as llm\n"
        "llm.create_client(llm.LlmConfig())\n"
        "llm.create_client(llm.LlmConfig(provider='openai'))\n"
        "llm.ClaudeClient(llm.LlmConfig())\n"
        "heavy = ('anthropic', 'httpx2', 'httpcore2', 'pydantic', 'cadquery', 'OCP', 'vtk', 'PySide6')\n"
        "print(sorted(m for m in heavy if m in sys.modules))\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60, check=True
    )
    assert done.stdout.strip() == "[]"


def _requirements() -> list[str]:
    text = (SRC.parent / "requirements.txt").read_text(encoding="utf-8")
    return [line.strip() for line in text.splitlines()]


def test_requirements_pin_the_sdk() -> None:
    assert "anthropic==2.14.0" in _requirements()


@pytest.mark.parametrize("package", ["httpx2", "httpcore2"])
def test_requirements_pin_the_http_stack(package: str) -> None:
    """claude_transport replaces internals of these two, so an upgrade must be deliberate."""
    assert f"{package}==2.16.2" in _requirements()
    assert version(package) == "2.16.2"
