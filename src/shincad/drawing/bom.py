"""Bill of materials of an assembly drawing: one row per distinct part file, with its quantity."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from shincad.drawing.source import ModelSource

__all__ = ["BOM_COLUMNS", "bom_rows", "bom_table"]

#: (header, width mm, row key)
BOM_COLUMNS = (("項次", 12.0, "item"), ("零件名稱", 58.0, "name"), ("數量", 14.0, "qty"), ("檔案", 52.0, "file"))


def bom_rows(source: ModelSource) -> list[dict[str, Any]]:
    """``[{"item": 1, "name": ..., "qty": n, "file": ..., "path": ...}, ...]`` in order of first appearance."""
    rows: list[dict[str, Any]] = []
    index: dict[str, dict[str, Any]] = {}
    for component in source.components:
        row = index.get(component.path)
        if row is None:
            row = {
                "item": len(rows) + 1,
                "name": Path(component.path).stem or component.name,
                "qty": 0,
                "file": Path(component.path).name,
                "path": component.path,
            }
            index[component.path] = row
            rows.append(row)
        row["qty"] += 1
    return rows


def bom_table(source: ModelSource) -> list[list[str]]:
    """The table as text rows, header first."""
    rows = [[header for header, _w, _k in BOM_COLUMNS]]
    for row in bom_rows(source):
        rows.append([str(row[key]) for _h, _w, key in BOM_COLUMNS])
    return rows
