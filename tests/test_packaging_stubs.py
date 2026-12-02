"""The packaged app leaves casadi, nlopt and the `vtk` aggregator out; packaging/rthook_stubs.py must keep CadQuery importable."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

PACKAGING = Path(__file__).resolve().parents[1] / "packaging"

_SCRIPT = """
import sys
sys.path.insert(0, {packaging!r})
import rthook_stubs
import cadquery
shape = cadquery.Workplane().box(1, 2, 3).val()
assert shape.toVtkPolyData(0.1, 0.1).GetNumberOfPoints() > 0
for name in ("casadi", "nlopt"):
    assert sys.modules[name].__file__.startswith("<stub"), name
try:
    sys.modules["casadi"].DM((1, 2))
except RuntimeError as exc:
    assert "not part of this ShinCAD build" in str(exc)
else:
    raise SystemExit("a stubbed casadi call must raise")
assert "vtkmodules.vtkWebCore" not in sys.modules and "vtkmodules.vtkRenderingVolume" not in sys.modules
print("STUBS OK")
"""


def test_cadquery_imports_and_meshes_with_the_build_stubs():
    result = subprocess.run(
        [sys.executable, "-I", "-c", _SCRIPT.format(packaging=str(PACKAGING))],
        capture_output=True, text=True, timeout=180,
    )
    assert "STUBS OK" in result.stdout, result.stdout + result.stderr
