"""Cut list (除料清單) of a weldment part: identical members grouped into rows, exportable to CSV.

The member records come from the resolved data of the last weldment feature (see
:mod:`shincad.core.weldment_features`), so the list always matches the bodies the part shows. Members count as
identical when description, length (0.01 mm) and the two cut angles (0.01°, either way round) agree.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from shincad.core.document import Part

__all__ = [
    "COLUMNS",
    "CutListRow",
    "cut_list",
    "cut_list_csv",
    "cut_list_table",
    "weldment_members",
    "write_cut_list_csv",
]

COLUMNS = ("項次", "數量", "說明", "長度 (mm)", "角度1 (°)", "角度2 (°)")
_WELD_TYPES = ("structural_member", "weld_trim", "end_cap", "gusset")


@dataclass
class CutListRow:
    item: int
    quantity: int
    description: str
    length: float
    angle1: float
    angle2: float
    kind: str = "member"
    #: names of the members in this row (``結構構件1[2]`` ...)
    members: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        """Tree label such as ``切割清單項目1(4)``: item number and quantity."""
        return f"切割清單項目{self.item}({self.quantity})"

    def as_cells(self) -> list[str]:
        return [
            str(self.item), str(self.quantity), self.description, f"{self.length:.2f}",
            f"{self.angle1:.2f}", f"{self.angle2:.2f}",
        ]


def weldment_members(part: "Part") -> list[dict]:
    """Records of all weldment bodies (members, caps, gussets) of the part, in build order."""
    found: list[dict] = []
    for feature in part.features:
        if feature.type not in _WELD_TYPES or feature.suppressed:
            continue
        status = part.statuses.get(feature.id)
        if status is None or status.state != "ok":
            continue
        data = part.resolved.get(feature.id)
        if isinstance(data, dict) and isinstance(data.get("members"), list):
            found = data["members"]  # each weldment feature lists everything up to itself
    return list(found)


def cut_list(part: "Part") -> list[CutListRow]:
    """The grouped cut list of ``part`` (empty when it has no weldment)."""
    rows: dict[tuple, CutListRow] = {}
    order: list[tuple] = []
    for record in weldment_members(part):
        kind = str(record.get("kind", "member"))
        a1, a2 = float(record.get("angle1", 0.0)), float(record.get("angle2", 0.0))
        low, high = sorted((round(a1, 2), round(a2, 2)))
        key = (kind, record.get("description", ""), round(float(record.get("length", 0.0)), 2), low, high)
        row = rows.get(key)
        if row is None:
            row = CutListRow(
                len(order) + 1, 0, str(record.get("description", "")), round(float(record.get("length", 0.0)), 2),
                a1 if a1 <= a2 else a2, a2 if a1 <= a2 else a1, kind,
            )
            rows[key] = row
            order.append(key)
        row.quantity += 1
        row.members.append(str(record.get("name", "")))
    return [rows[key] for key in order]


def cut_list_table(rows: list[CutListRow]) -> tuple[list[str], list[list[str]]]:
    """``(columns, cell texts)`` for tables (the dialog and the drawing)."""
    return list(COLUMNS), [row.as_cells() for row in rows]


def cut_list_csv(rows: list[CutListRow]) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(COLUMNS)
    for row in rows:
        writer.writerow(row.as_cells())
    return buffer.getvalue()


def write_cut_list_csv(path: str | Path, rows: list[CutListRow]) -> None:
    """Write the CSV as UTF-8 with a byte-order mark (Excel opens the Chinese headers correctly)."""
    Path(path).write_text(cut_list_csv(rows), encoding="utf-8-sig", newline="")
