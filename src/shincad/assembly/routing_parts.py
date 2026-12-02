"""Built-in electrical part library: generated ``.shcad`` files so routing can be tried without modelling.

Parts (all in mm, mounting face at the bottom, Z up):

- ``connector_2pin`` 2 腳接頭 -- one CPoint on top, pins 1 and 2;
- ``connector_4pin`` 4 腳接頭 -- one CPoint on top, pins 1..4;
- ``p_clip`` P 型線夾 -- a ring on a tab with an RPoint through the ring (inner diameter 8 mm);
- ``terminal_block`` 端子台 -- two CPoints (A side -X with pins A1..A4, B side +X with pins B1..B4).

The files are written once into the user's folder (``%APPDATA%\\shincad\\routing_parts``) and rewritten when
the generator's version changes. The CPoints use fixed coordinates and explicit directions, so the parts do
not depend on face numbering.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from shincad.core.document import Document
from shincad.core.features import Feature
from shincad.core.fileio import save_document

__all__ = ["BUILTIN_PARTS", "BuiltinPart", "builtin_dir", "ensure_builtin_parts", "generate_part"]

_VERSION = 1


@dataclass(frozen=True)
class BuiltinPart:
    key: str
    label: str
    description: str


BUILTIN_PARTS = (
    BuiltinPart("connector_2pin", "2 腳接頭", "頂面一個連接點（腳位 1、2）"),
    BuiltinPart("connector_4pin", "4 腳接頭", "頂面一個連接點（腳位 1～4）"),
    BuiltinPart("p_clip", "P 型線夾", "環形線夾，環內一個佈線點（內徑 8 mm）"),
    BuiltinPart("terminal_block", "端子台", "兩側各一個連接點（A 側 A1～A4、B 側 B1～B4）"),
)


def builtin_dir() -> Path:
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "shincad" / "routing_parts"
    return Path.home() / ".config" / "shincad" / "routing_parts"


def _box(dx: float, dy: float, dz: float, x: float, y: float, z: float) -> dict:
    return {"dx": dx, "dy": dy, "dz": dz, "x": x, "y": y, "z": z}


def _cpoint(xyz: tuple[float, float, float], direction: tuple[float, float, float], pins: list[str], stub: float = 10.0) -> dict:
    return {"source": {"kind": "point", "xyz": list(xyz)}, "direction": list(direction), "pins": pins, "stub": stub}


def _connector(width: float, pins: list[str]) -> list[tuple[str, str, dict]]:
    return [
        ("box", "底座", _box(width + 4, 10, 2, -2, -2, -2)),
        ("box", "本體", _box(width, 6, 8, 0, 0, 0)),
        ("cpoint", "連接點1", _cpoint((width / 2, 3, 8), (0, 0, 1), pins)),
    ]


def _features(key: str) -> list[tuple[str, str, dict]]:
    if key == "connector_2pin":
        return _connector(12, ["1", "2"])
    if key == "connector_4pin":
        return _connector(20, ["1", "2", "3", "4"])
    if key == "p_clip":
        return [
            ("box", "安裝片", _box(16, 6, 2, -8, 0, 0)),
            ("cylinder", "外環", {"radius": 6, "height": 6, "x": 0, "y": 0, "z": 8, "axis": "y"}),
            ("cylinder", "內孔", {"radius": 4, "height": 6, "x": 0, "y": 0, "z": 8, "axis": "y", "mode": "cut"}),
            (
                "rpoint", "佈線點1",
                {"source": {"kind": "point", "xyz": [0, 3, 8]}, "direction": [0, 1, 0], "inner_diameter": 8},
            ),
        ]
    if key == "terminal_block":
        return [
            ("box", "本體", _box(40, 12, 14, 0, 0, 0)),
            ("cpoint", "A 側", _cpoint((0, 6, 7), (-1, 0, 0), ["A1", "A2", "A3", "A4"])),
            ("cpoint", "B 側", _cpoint((40, 6, 7), (1, 0, 0), ["B1", "B2", "B3", "B4"])),
        ]
    raise KeyError(f"沒有內建零件 '{key}'")


def generate_part(key: str, path: str | os.PathLike) -> Path:
    """Write the built-in part ``key`` to ``path`` (a ``.shcad`` file)."""
    label = next(p.label for p in BUILTIN_PARTS if p.key == key)
    document = Document(name=label)
    part = document.add_part(label)
    for type_name, name, params in _features(key):
        part.insert_feature(Feature(id=document.new_id("f"), type=type_name, name=name, params=params))
    document.rebuild_all()
    bad = [(f.name, s.message) for f in part.features if (s := part.statuses[f.id]).state == "error"]
    if bad:
        raise RuntimeError(f"內建零件 {key} 建構失敗：{bad}")
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    save_document(document, target)
    return target


def ensure_builtin_parts(directory: str | os.PathLike | None = None) -> dict[str, Path]:
    """Make sure the built-in part files exist (and are current); returns key -> path."""
    folder = Path(directory) if directory is not None else builtin_dir()
    folder.mkdir(parents=True, exist_ok=True)
    marker = folder / ".version"
    current = marker.read_text(encoding="utf-8").strip() if marker.is_file() else ""
    stale = current != str(_VERSION)
    paths: dict[str, Path] = {}
    for item in BUILTIN_PARTS:
        target = folder / f"{item.key}.shcad"
        if stale or not target.is_file():
            generate_part(item.key, target)
        paths[item.key] = target
    if stale:
        marker.write_text(str(_VERSION), encoding="utf-8")
    return paths
