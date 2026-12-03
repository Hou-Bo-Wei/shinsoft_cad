"""Reading STEP / IGES files into bodies, and keeping a shape inside a ``.shcad`` as text.

An imported body has no history; the document stores its geometry as BREP text (zlib-compressed and base64-encoded
so the project file stays a JSON text file) in the parameters of the ``imported_body`` feature.
Failures raise :class:`KernelError` with a zh-TW message.
"""

from __future__ import annotations

import base64
import os
import tempfile
import zlib
from functools import lru_cache
from pathlib import Path

import cadquery
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import BRepBuilderAPI_Sewing
from OCP.BRepTools import BRepTools
from OCP.IFSelect import IFSelect_RetDone
from OCP.IGESControl import IGESControl_Reader
from OCP.ShapeFix import ShapeFix_Solid
from OCP.STEPControl import STEPControl_Reader
from OCP.TopoDS import TopoDS_Shape

from shincad.kernel.errors import KernelError

__all__ = [
    "IMPORT_EXTENSIONS",
    "format_of",
    "pack_shape",
    "read_cad_file",
    "unpack_shape",
]

#: File suffix (lower case, with the dot) -> format name.
IMPORT_EXTENSIONS = {".step": "step", ".stp": "step", ".iges": "iges", ".igs": "iges"}
_MIN_VOLUME = 1e-9


def format_of(path: str | Path) -> str:
    """``"step"`` or ``"iges"`` by file suffix; :class:`KernelError` for anything else."""
    suffix = Path(path).suffix.lower()
    try:
        return IMPORT_EXTENSIONS[suffix]
    except KeyError:
        raise KernelError(f"不支援的檔案格式 {suffix or '（沒有副檔名）'}：只能匯入 STEP（.step／.stp）與 IGES（.iges／.igs）") from None


def read_cad_file(path: str | Path) -> cadquery.Shape:
    """The solids of a STEP or IGES file as one shape (solid or compound), units in mm."""
    target = Path(path)
    kind = format_of(target)
    if not target.is_file():
        raise KernelError(f"找不到檔案：{target}")
    reader = STEPControl_Reader() if kind == "step" else IGESControl_Reader()
    try:
        status = reader.ReadFile(str(target))
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"讀取 {target.name} 失敗：{exc}") from None
    if status != IFSelect_RetDone:
        raise KernelError(f"無法讀取 {target.name}：檔案損毀或不是有效的 {kind.upper()} 檔")
    try:
        reader.TransferRoots()
        shape = cadquery.Shape.cast(reader.OneShape())
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"轉換 {target.name} 的內容失敗：{exc}") from None
    return _solids_from(shape, target.name)


def _solids_from(shape: cadquery.Shape, name: str) -> cadquery.Shape:
    """Solids of the file; closed shells without a solid wrapper are turned into solids."""
    solids = [s for s in shape.Solids() if abs(s.Volume()) > _MIN_VOLUME]
    if not solids:
        for shell in _sewn_shells(shape):
            fixer = ShapeFix_Solid()
            candidate = cadquery.Solid(fixer.SolidFromShell(shell.wrapped))
            if candidate.Volume() > _MIN_VOLUME and candidate.isValid():
                solids.append(candidate)
    if not solids:
        raise KernelError(f"{name} 裡沒有實體（只有曲面或線，不能當作本體匯入）")
    solids = [_upright(s) for s in solids]
    return solids[0] if len(solids) == 1 else cadquery.Compound.makeCompound(solids)


def _sewn_shells(shape: cadquery.Shape) -> list[cadquery.Shape]:
    """Shells of the file; loose faces (IGES has no solids) are sewn together first."""
    shells = list(shape.Shells())
    if shells:
        return shells
    faces = list(shape.Faces())
    if not faces:
        return []
    sewing = BRepBuilderAPI_Sewing(1e-4)
    for face in faces:
        sewing.Add(face.wrapped)
    sewing.Perform()
    return list(cadquery.Shape.cast(sewing.SewedShape()).Shells())


def _upright(solid: cadquery.Solid) -> cadquery.Solid:
    """A solid whose volume is positive (some exporters write the shell inside out)."""
    if solid.Volume() >= 0:
        return solid
    fixer = ShapeFix_Solid(solid.wrapped)
    fixer.Perform()
    return cadquery.Solid(fixer.Solid())


# ---------------------------------------------------------------------------
# keeping a shape in the project file
# ---------------------------------------------------------------------------


def pack_shape(shape: cadquery.Shape) -> str:
    """BREP text of ``shape``, zlib-compressed and base64-encoded (ASCII, safe inside JSON)."""
    fd, name = tempfile.mkstemp(suffix=".brep")
    os.close(fd)
    try:
        if not BRepTools.Write_s(shape.wrapped, name):
            raise KernelError("無法把形狀寫成 BREP 文字")
        raw = Path(name).read_bytes()
    finally:
        try:
            os.unlink(name)
        except OSError:
            pass
    return base64.b64encode(zlib.compress(raw, 6)).decode("ascii")


@lru_cache(maxsize=8)
def _unpack(data: str) -> cadquery.Shape:
    try:
        raw = zlib.decompress(base64.b64decode(data.encode("ascii")))
    except Exception:  # noqa: BLE001
        raise KernelError("輸入本體的資料損毀（無法解壓縮）") from None
    fd, name = tempfile.mkstemp(suffix=".brep")
    os.close(fd)
    try:
        Path(name).write_bytes(raw)
        shape = TopoDS_Shape()
        if not BRepTools.Read_s(shape, name, BRep_Builder()):
            raise KernelError("輸入本體的資料損毀（無法讀取 BREP）")
    finally:
        try:
            os.unlink(name)
        except OSError:
            pass
    return cadquery.Shape.cast(shape)


def unpack_shape(data: str) -> cadquery.Shape:
    """Inverse of :func:`pack_shape` (decoded shapes are cached; they are never modified in place)."""
    if not isinstance(data, str) or not data:
        raise KernelError("輸入本體沒有幾何資料")
    return _unpack(data)
