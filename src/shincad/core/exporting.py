"""Unified part export entry point dispatching by file extension."""

from __future__ import annotations

import dataclasses
import math
import os
from pathlib import Path

from shincad.core.document import Part
from shincad.kernel import export

__all__ = [
    "EXPORT_FORMATS",
    "ExportError",
    "ExportResult",
    "export_filter_string",
    "export_part",
]

EXPORT_FORMATS: dict[str, str] = {
    ".stl": "STL（網格）",
    ".step": "STEP",
    ".stp": "STEP",
    ".obj": "OBJ（網格）",
}

_DEFAULT_TOLERANCE = 0.1

_TOLERANCE_MESSAGE = (
    "{name} 必須是有限正數且在 [{min}, {max}] 範圍內，收到 {value!r}"
)


@dataclasses.dataclass(frozen=True)
class ExportResult:
    """Outcome of one export: where it went, format, and rebuild warnings."""

    path: str
    format: str
    warnings: tuple[str, ...]


class ExportError(Exception):
    """Raised when exporting a part fails; message is zh-TW for the user."""


def export_filter_string() -> str:
    """Build a Qt-style file dialog filter from EXPORT_FORMATS."""
    by_format: dict[str, list[str]] = {}
    for ext, name in EXPORT_FORMATS.items():
        by_format.setdefault(name, []).append(ext)
    parts = []
    for name, exts in by_format.items():
        joined = " ".join(f"*{ext}" for ext in exts)
        parts.append(f"{name} ({joined})")
    return ";;".join(parts)


def _check_options(options: dict) -> dict:
    unknown = set(options) - {"binary", "tolerance", "angular_tolerance"}
    if unknown:
        raise ExportError(f"不支援的匯出選項：{sorted(unknown)!r}")

    binary = options.get("binary", True)
    if not isinstance(binary, bool):
        raise ExportError(f"binary 選項必須是 True 或 False，目前為 {binary!r}")

    tolerance = options.get("tolerance", _DEFAULT_TOLERANCE)
    if isinstance(tolerance, bool) or not isinstance(tolerance, (int, float)):
        raise ExportError(_tolerance_message("tolerance", tolerance))
    number = float(tolerance)
    if not math.isfinite(number) or not 1e-6 <= number <= 1e6:
        raise ExportError(_tolerance_message("tolerance", tolerance))

    angular = options.get("angular_tolerance", _DEFAULT_TOLERANCE)
    if isinstance(angular, bool) or not isinstance(angular, (int, float)):
        raise ExportError(_tolerance_message("angular_tolerance", angular))
    number = float(angular)
    if not math.isfinite(number) or not 1e-6 <= number <= 1e6:
        raise ExportError(_tolerance_message("angular_tolerance", angular))

    return {"binary": binary, "tolerance": float(tolerance), "angular_tolerance": float(angular)}


def _tolerance_message(name: str, value: object) -> str:
    return _TOLERANCE_MESSAGE.format(name=name, min=1e-6, max=1e6, value=value)


def _collect_warnings(part: Part) -> tuple[str, ...]:
    warnings: list[str] = []
    rollback_index: int | None = None
    for index, feature in enumerate(part.features):
        status = part.statuses.get(feature.id)
        if status is None:
            continue
        if status.state == "error":
            warnings.append(f"特徵 '{feature.name}' 重建失敗，匯出的是失敗前的形狀")
        elif status.state == "rolled_back" and rollback_index is None:
            rollback_index = index
    if rollback_index is not None:
        warnings.append(
            f"第 {rollback_index + 1} 個特徵起因回溯棒位置而未匯出"
        )
    return tuple(warnings)


def export_part(part: Part, path: str | os.PathLike[str], **options) -> ExportResult:
    """Export ``part.shape`` to ``path``; format is chosen by the extension."""
    if part is None:
        raise ExportError("沒有可匯出的零件：part 是 None")
    ext = Path(path).suffix.lower()
    if ext not in EXPORT_FORMATS:
        supported = "、".join(sorted(EXPORT_FORMATS))
        raise ExportError(
            f"不支援的匯出格式副檔名：{ext!r}；支援的格式有 {supported}"
        )
    if part.shape is None:
        raise ExportError("零件沒有實體可匯出，請先重建成功再匯出")

    checked = _check_options(options)
    try:
        if ext == ".stl":
            export.export_stl(
                part.shape,
                path,
                tolerance=checked["tolerance"],
                angular_tolerance=checked["angular_tolerance"],
                binary=checked["binary"],
            )
        elif ext in (".step", ".stp"):
            export.export_step(part.shape, path)
        else:
            export.export_obj(
                part.shape,
                path,
                tolerance=checked["tolerance"],
                angular_tolerance=checked["angular_tolerance"],
            )
    except ExportError:
        raise
    except Exception as exc:
        raise ExportError(f"匯出到 {path} 失敗：{exc}") from exc

    return ExportResult(
        path=str(path), format=EXPORT_FORMATS[ext], warnings=_collect_warnings(part)
    )
