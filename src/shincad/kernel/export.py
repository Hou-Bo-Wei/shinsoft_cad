"""STL / STEP export and STEP import."""

from __future__ import annotations

from pathlib import Path

import cadquery


def _prepare_dir(path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def export_stl(
    shape: cadquery.Shape,
    path: str | Path,
    tolerance: float = 0.1,
    angular_tolerance: float = 0.1,
    binary: bool = True,
) -> None:
    """Export a shape to STL (binary by default)."""
    p = _prepare_dir(path)
    cadquery.exporters.export(
        shape,
        str(p),
        exportType=cadquery.occ_impl.exporters.ExportTypes.STL,
        tolerance=tolerance,
        angularTolerance=angular_tolerance,
        opt={"ascii": not binary},
    )


def export_step(shape: cadquery.Shape, path: str | Path) -> None:
    """Export a shape to STEP."""
    p = _prepare_dir(path)
    cadquery.exporters.export(
        shape,
        str(p),
        exportType=cadquery.occ_impl.exporters.ExportTypes.STEP,
    )


def import_step(path: str | Path) -> cadquery.Shape:
    """Import a STEP file and return the resulting shape."""
    imported = cadquery.importers.importStep(str(path))
    return imported.val()
