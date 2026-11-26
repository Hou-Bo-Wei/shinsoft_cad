"""Importing the llm package must stay cheap."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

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


def test_requirements_pin_the_sdk() -> None:
    requirements = (SRC.parent / "requirements.txt").read_text(encoding="utf-8").splitlines()
    assert "anthropic==2.14.0" in [line.strip() for line in requirements]
