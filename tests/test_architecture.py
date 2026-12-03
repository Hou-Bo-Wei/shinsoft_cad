import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "shincad"
BANNED_LAYERS = ["core", "kernel", "sketch", "sketch3d", "assembly", "drawing", "llm", "simulation", "tutorials"]
BANNED_MODULES = {"PySide6", "vtk", "vtkmodules"}


def _iter_layer_files():
    for layer in BANNED_LAYERS:
        layer_dir = SRC / layer
        assert layer_dir.is_dir(), f"missing package dir: {layer_dir}"
        yield from layer_dir.rglob("*.py")


def _imports_of(tree: ast.AST) -> list[str]:
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.append(node.module.split(".")[0])
    return names


@pytest.mark.parametrize("path", list(_iter_layer_files()), ids=lambda p: str(p.relative_to(SRC)))
def test_no_gui_imports_in_lower_layers(path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    roots = _imports_of(tree)
    bad = sorted(set(roots) & BANNED_MODULES)
    assert not bad, f"{path} imports banned modules: {bad}"


def test_kernel_must_not_import_core():
    """kernel is below core in the dependency direction and must not import it."""
    kernel_dir = SRC / "kernel"
    violations = []
    for path in kernel_dir.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "shincad.core" or alias.name.startswith("shincad.core."):
                        violations.append(f"{path.name}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                if node.module == "shincad.core" or node.module.startswith("shincad.core."):
                    violations.append(f"{path.name}: from {node.module} import ...")
    assert not violations, f"kernel files import shincad.core: {violations}"


def test_src_never_imports_the_vtk_aggregator():
    """The packaged app has no `vtk` aggregator module (see packaging/shincad.spec): use shincad.gui.vtk_api."""
    violations = []
    for path in SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            else:
                continue
            violations += [f"{path.relative_to(SRC)}: {name}" for name in names if name in ("vtk", "vtkmodules.all")]
    assert not violations, violations
