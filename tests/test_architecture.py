import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "shincad"
BANNED_LAYERS = ["core", "kernel", "sketch", "assembly", "drawing", "llm"]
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
