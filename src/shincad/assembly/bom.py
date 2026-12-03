"""組合件材料明細表 (bill of materials) of an assembly: one row per distinct file with its quantity.

Three layouts, as in SolidWorks: ``top`` (the components of this assembly; a subassembly is one row),
``indented`` (a subassembly row is followed by its own components, numbered 2.1, 2.2, ...) and ``parts``
(only the parts, subassemblies unpacked, quantities multiplied through). The CSV export and the BOM panel of the
assembly window share these rows; the drawing BOM (``drawing/bom.py``) keeps its own simpler table.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from pathlib import Path

from shincad.assembly.library import ASSEMBLY_SUFFIX, SubNode, library
from shincad.assembly.model import Assembly

__all__ = ["BOM_HEADERS", "BOM_MODES", "BomRow", "bom_csv", "build_bom", "write_bom_csv"]

BOM_MODES = ("top", "indented", "parts")
BOM_HEADERS = ("項次", "零件名稱", "數量", "說明", "材質", "檔案")


@dataclass
class BomRow:
    #: 項次: "1", "2" ... and "2.1" for the components of subassembly 2 in the indented layout.
    item: str
    name: str
    qty: int
    description: str = ""
    material: str = ""
    file: str = ""
    path: str = ""
    #: 0 = this assembly, 1 = inside a subassembly (indented layout only).
    level: int = 0
    is_assembly: bool = False

    def cells(self) -> list[str]:
        indent = "　" * self.level
        return [self.item, f"{indent}{self.name}", str(self.qty), self.description, self.material, self.file]


def _row(item: str, path: str, qty: int, level: int = 0, config: str = "") -> BomRow:
    props = library.properties(path, config) if path else {}
    return BomRow(
        item=item,
        name=(Path(path).stem or path) + (f"〔{config}〕" if config else ""),
        qty=qty,
        description=props.get("description", ""),
        material=props.get("material", ""),
        file=Path(path).name,
        path=path,
        level=level,
        is_assembly=path.lower().endswith(ASSEMBLY_SUFFIX),
    )


def _counted(paths: list) -> list[tuple]:
    """``[(key, count)]`` in order of first appearance (a key is a path, or ``(path, configuration)``)."""
    counts: dict = {}
    for path in paths:
        counts[path] = counts.get(path, 0) + 1
    return list(counts.items())


def _leaves(nodes: tuple[SubNode, ...], times: int, into: dict) -> None:
    for node in nodes:
        if node.suppressed:
            continue
        if node.kind == "assembly":
            _leaves(node.children, times, into)
        else:
            into[(node.path, node.config)] = into.get((node.path, node.config), 0) + times


def build_bom(assembly: Assembly, mode: str = "top") -> list[BomRow]:
    """The BOM rows of ``assembly`` (suppressed components are left out)."""
    if mode not in BOM_MODES:
        raise ValueError(f"未知的明細表方式 {mode!r}（可用：{'、'.join(BOM_MODES)}）")
    active = [(c.part_path, c.config) for c in assembly.components if not c.suppressed]
    rows: list[BomRow] = []
    if mode == "parts":
        leaves: dict = {}
        for (path, config), count in _counted(active):
            if path.lower().endswith(ASSEMBLY_SUFFIX):
                _leaves(library.children(path), count, leaves)
            else:
                leaves[(path, config)] = leaves.get((path, config), 0) + count
        return [_row(str(i), path, qty, config=config) for i, ((path, config), qty) in enumerate(leaves.items(), start=1)]
    for i, ((path, config), qty) in enumerate(_counted(active), start=1):
        row = _row(str(i), path, qty, config=config)
        rows.append(row)
        if mode == "indented" and row.is_assembly:
            rows.extend(_nested(library.children(path), str(i), 1))
    return rows


def _nested(nodes: tuple[SubNode, ...], prefix: str, level: int) -> list[BomRow]:
    rows: list[BomRow] = []
    counted = _counted([(n.path, n.config) for n in nodes if not n.suppressed])
    by_path = {n.path: n for n in nodes}
    for i, ((path, config), qty) in enumerate(counted, start=1):
        row = _row(f"{prefix}.{i}", path, qty, level, config)
        rows.append(row)
        if row.is_assembly:
            rows.extend(_nested(by_path[path].children, row.item, level + 1))
    return rows


def bom_csv(rows: list[BomRow]) -> str:
    """The table as CSV text (header first, Traditional Chinese headers, the name indented by nesting level)."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(BOM_HEADERS)
    for row in rows:
        writer.writerow(row.cells())
    return buffer.getvalue()


def write_bom_csv(rows: list[BomRow], path: str | Path) -> Path:
    """Write the CSV with a UTF-8 BOM so Excel shows the Chinese headers correctly."""
    target = Path(path)
    target.write_text(bom_csv(rows), encoding="utf-8-sig", newline="")
    return target
