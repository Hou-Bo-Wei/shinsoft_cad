"""STL / STEP / OBJ export and STEP import."""

from __future__ import annotations

import math
import os
import tempfile
from pathlib import Path

import cadquery
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

from shincad.kernel.errors import KernelError
from shincad.kernel.mesh import tessellate
from shincad.kernel.surfaces import has_surface_bodies

_MIN_TOLERANCE = 1e-6
_MAX_TOLERANCE = 1e6

_TOLERANCE_MESSAGE = (
    "{name} 必須是有限正數且在 [{min}, {max}] 範圍內，收到 {value!r}"
)


def _check_tolerance(name: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            _TOLERANCE_MESSAGE.format(
                name=name, min=_MIN_TOLERANCE, max=_MAX_TOLERANCE, value=value
            )
        )
    number = float(value)
    if (
        not math.isfinite(number)
        or number < _MIN_TOLERANCE
        or number > _MAX_TOLERANCE
    ):
        raise ValueError(
            _TOLERANCE_MESSAGE.format(
                name=name, min=_MIN_TOLERANCE, max=_MAX_TOLERANCE, value=value
            )
        )
    return number


def _check_shape(shape: object, target: Path) -> cadquery.Shape:
    if not isinstance(shape, cadquery.Shape):
        raise KernelError("傳入的形狀不是有效的 cadquery.Shape")
    if len(shape.Solids()) == 0 and not has_surface_bodies(shape):  # surface bodies (曲面) are exported too
        raise KernelError(f"形狀沒有任何實體（Solid），無法匯出到 {target.name}")
    return shape


def _prepare_dir(path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _check_target(p: Path) -> None:
    if p.is_dir():
        raise KernelError(f"匯出目標 {p} 是資料夾，無法寫入檔案")


def _fresh_shape(shape: cadquery.Shape) -> cadquery.Shape:
    # OCC 會把舊的三角網格快取在形狀上，中途改變精度時可能直接沿用，
    # 因此每次匯出都用未三角化的副本，避免殘留網格污染結果。
    try:
        return shape.copy(mesh=False)
    except Exception as exc:
        raise KernelError(f"匯出前的形狀複製失敗：{exc}") from exc


def _atomic_export(target: Path, write) -> None:
    """Write to a temp file next to ``target``, verify it, then replace.

    Writing via a temp file keeps an earlier good export intact when OCC
    fails silently (it may neither raise nor leave a complete file).
    """
    tmp: Path | None = None
    try:
        fd, name = tempfile.mkstemp(
            prefix=f"{target.stem}.",
            suffix=target.suffix or ".tmp",
            dir=target.parent,
        )
        tmp = Path(name)
        os.close(fd)
        write(tmp)
        if not tmp.is_file():
            raise KernelError(f"匯出失敗：沒有產生 {target.name} 的檔案內容")
        if tmp.stat().st_size == 0:
            raise KernelError(f"匯出失敗：{target.name} 的內容是空的")
        os.replace(tmp, target)
    except KernelError:
        raise
    except Exception as exc:
        raise KernelError(str(exc)) from exc
    finally:
        if tmp is not None and tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def export_stl(
    shape: cadquery.Shape,
    path: str | Path,
    tolerance: float = 0.1,
    angular_tolerance: float = 0.1,
    binary: bool = True,
) -> None:
    """Export a shape to STL (binary by default)."""
    tol = _check_tolerance("tolerance", tolerance)
    ang = _check_tolerance("angular_tolerance", angular_tolerance)
    p = Path(path)
    _check_shape(shape, p)
    _check_target(p)
    _prepare_dir(p)

    def write(tmp: Path) -> None:
        work = _fresh_shape(shape)
        if not work.exportStl(
            str(tmp), tolerance=tol, angularTolerance=ang, ascii=not binary
        ):
            raise KernelError(f"OCC 寫出 STL 沒有回報成功：{p.name}")

    _atomic_export(p, write)


def export_step(shape: cadquery.Shape, path: str | Path) -> None:
    """Export a shape to STEP."""
    p = Path(path)
    _check_shape(shape, p)
    _check_target(p)
    _prepare_dir(p)

    def write(tmp: Path) -> None:
        writer = STEPControl_Writer()
        status = writer.Transfer(shape.wrapped, STEPControl_AsIs)
        if status != IFSelect_RetDone:
            raise KernelError(f"OCC 轉換 STEP 沒有回報成功：{p.name}")
        if writer.Write(str(tmp)) != IFSelect_RetDone:
            raise KernelError(f"OCC 寫出 STEP 沒有回報成功：{p.name}")

    _atomic_export(p, write)


def import_step(path: str | Path) -> cadquery.Shape:
    """Import a STEP file and return the resulting shape."""
    imported = cadquery.importers.importStep(str(path))
    return imported.val()


def export_obj(
    shape: cadquery.Shape,
    path: str | Path,
    tolerance: float = 0.1,
    angular_tolerance: float = 0.1,
) -> None:
    """Export a shape to Wavefront OBJ using the shared tessellation."""
    tol = _check_tolerance("tolerance", tolerance)
    ang = _check_tolerance("angular_tolerance", angular_tolerance)
    p = Path(path)
    _check_shape(shape, p)
    _check_target(p)
    _prepare_dir(p)

    def write(tmp: Path) -> None:
        vertices, triangles = tessellate(_fresh_shape(shape), tol, ang)
        if len(triangles) == 0:
            raise KernelError(f"三角化沒有產生任何三角形，無法匯出 OBJ 到 {p.name}")
        lines = ["o ShincAD"]
        fmt = "v {:.9g} {:.9g} {:.9g}"
        lines.extend(fmt.format(v[0], v[1], v[2]) for v in vertices)
        for tri in triangles:
            lines.append(f"f {tri[0] + 1} {tri[1] + 1} {tri[2] + 1}")
        text = "\n".join(lines) + "\n"
        tmp.write_text(text, encoding="utf-8", newline="\n")

    _atomic_export(p, write)
