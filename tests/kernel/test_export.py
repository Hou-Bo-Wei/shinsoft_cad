import struct
import math
import os
import stat

import cadquery
import pytest

from OCP.IFSelect import IFSelect_RetDone, IFSelect_RetError

import shincad.kernel.export as export_module
from shincad.kernel.errors import KernelError
from shincad.kernel.export import export_step, export_stl, import_step
from shincad.kernel.primitives import make_box, make_cylinder, make_sphere


def read_tri_count(binary_stl_path):
    data = binary_stl_path.read_bytes()
    return struct.unpack("<I", data[80:84])[0]


def test_binary_stl(tmp_path):
    box = make_box(10.0, 20.0, 30.0)
    path = tmp_path / "out.stl"
    export_stl(box, path)
    data = path.read_bytes()
    tri_count = struct.unpack("<I", data[80:84])[0]
    assert len(data) == 84 + 50 * tri_count
    assert tri_count == 12


def test_ascii_stl(tmp_path):
    box = make_box(10.0, 20.0, 30.0)
    path = tmp_path / "out_ascii.stl"
    export_stl(box, path, binary=False)
    assert path.read_bytes().startswith(b"solid")


def test_step_roundtrip(tmp_path):
    box = make_box(10.0, 20.0, 30.0)
    path = tmp_path / "out.step"
    export_step(box, path)
    assert path.exists()
    imported = import_step(path)
    bb_src = box.BoundingBox()
    bb_dst = imported.BoundingBox()
    assert math.isclose(box.Volume(), imported.Volume(), rel_tol=1e-6)
    for a, b in (
        (bb_src.xlen, bb_dst.xlen),
        (bb_src.ylen, bb_dst.ylen),
        (bb_src.zlen, bb_dst.zlen),
    ):
        assert math.isclose(a, b, rel_tol=1e-6)


def test_step_roundtrip_compound(tmp_path):
    box = make_box(10.0, 20.0, 30.0)
    cylinder = make_cylinder(3.0, 10.0)
    compound = cadquery.Compound.makeCompound([box, cylinder])
    path = tmp_path / "multi.step"
    export_step(compound, path)
    imported = import_step(path)
    assert len(imported.Solids()) == 2
    solid_volume = sum(solid.Volume() for solid in imported.Solids())
    assert math.isclose(solid_volume, compound.Volume(), rel_tol=1e-6)


def test_export_creates_missing_dirs(tmp_path):
    box = make_box(5.0, 5.0, 5.0)
    stl_path = tmp_path / "a" / "b" / "out.stl"
    step_path = tmp_path / "c" / "d" / "out.step"
    export_stl(box, stl_path)
    export_step(box, step_path)
    assert stl_path.exists()
    assert step_path.exists()


def test_export_stl_rejects_directory(tmp_path):
    target = tmp_path / "folder"
    target.mkdir()
    box = make_box(5.0, 5.0, 5.0)
    with pytest.raises(KernelError, match="資料夾"):
        export_stl(box, target)
    assert list(tmp_path.iterdir()) == [target]


def test_export_stl_rejects_illegal_filename(tmp_path):
    box = make_box(5.0, 5.0, 5.0)
    with pytest.raises(KernelError, match=r"ba\?d\*"):
        export_stl(box, tmp_path / "ba?d*.stl")
    assert list(tmp_path.iterdir()) == []


def test_export_stl_empty_compound_fails_without_target(tmp_path):
    compound = cadquery.Compound.makeCompound([])
    target = tmp_path / "empty.stl"
    with pytest.raises(KernelError, match="實體"):
        export_stl(compound, target)
    assert not target.exists()
    assert list(tmp_path.glob("*.tmp")) == []


def test_export_stl_readonly_target_kept_intact(tmp_path):
    target = tmp_path / "out.stl"
    target.write_bytes(b"KEEPME")
    os.chmod(target, stat.S_IREAD)
    try:
        box = make_box(5.0, 5.0, 5.0)
        with pytest.raises(KernelError, match="存取被拒") as excinfo:
            export_stl(box, target)
        assert isinstance(excinfo.value.__cause__, OSError)
        assert target.read_bytes() == b"KEEPME"
        assert set(p.name for p in tmp_path.iterdir()) == {"out.stl"}
    finally:
        os.chmod(target, stat.S_IWRITE)


def _fake_exportstl(response):
    def fake(self, fileName, tolerance=0.001, angularTolerance=0.1, ascii=False):
        if isinstance(response, BaseException):
            raise response
        if response is None:  # 模擬 OCC 沒有寫出任何東西
            return True
        return response

    return fake


def test_export_stl_occ_reports_false(tmp_path, monkeypatch):
    target = tmp_path / "out.stl"
    target.write_bytes(b"KEEPME")
    box = make_box(5.0, 5.0, 5.0)
    monkeypatch.setattr(cadquery.Shape, "exportStl", _fake_exportstl(False))
    with pytest.raises(KernelError):
        export_stl(box, target)
    assert target.read_bytes() == b"KEEPME"
    assert set(p.name for p in tmp_path.iterdir()) == {"out.stl"}


def test_export_stl_occ_raises(tmp_path, monkeypatch):
    target = tmp_path / "out.stl"
    target.write_bytes(b"KEEPME")
    box = make_box(5.0, 5.0, 5.0)
    monkeypatch.setattr(
        cadquery.Shape, "exportStl", _fake_exportstl(RuntimeError("occ boom"))
    )
    with pytest.raises(KernelError, match="occ boom") as excinfo:
        export_stl(box, target)
    assert isinstance(excinfo.value.__cause__, RuntimeError)
    assert target.read_bytes() == b"KEEPME"
    assert set(p.name for p in tmp_path.iterdir()) == {"out.stl"}


def test_export_stl_occ_writes_nothing(tmp_path, monkeypatch):
    target = tmp_path / "out.stl"
    target.write_bytes(b"KEEPME")
    box = make_box(5.0, 5.0, 5.0)
    monkeypatch.setattr(cadquery.Shape, "exportStl", _fake_exportstl(None))
    with pytest.raises(KernelError, match="空的"):
        export_stl(box, target)
    assert target.read_bytes() == b"KEEPME"
    assert set(p.name for p in tmp_path.iterdir()) == {"out.stl"}


def test_stl_tolerance_used_on_same_object(tmp_path):
    sphere = make_sphere(20.0)
    fine_path = tmp_path / "fine.stl"
    coarse_path = tmp_path / "coarse.stl"

    export_stl(sphere, fine_path, tolerance=0.5, angular_tolerance=0.5)
    fine_count = read_tri_count(fine_path)

    export_stl(sphere, coarse_path, tolerance=2.0, angular_tolerance=2.0)
    coarse_count = read_tri_count(coarse_path)

    # 重新以同一物件匯出細網格，排除「第一次真的就是粗的」的可能。
    again_path = tmp_path / "again.stl"
    export_stl(sphere, again_path, tolerance=0.5, angular_tolerance=0.5)
    again_count = read_tri_count(again_path)

    assert coarse_count < fine_count
    assert fine_count == again_count


def test_stl_tolerance_boundary_accepted_and_rejected(tmp_path):
    box = make_box(5.0, 5.0, 5.0)
    # 平面不需細分，1e-6 仍能寫出檔案；1e6 也在允許範圍內。
    export_stl(box, tmp_path / "lo.stl", tolerance=1e-6, angular_tolerance=1e-6)
    export_stl(box, tmp_path / "hi.stl", tolerance=1e6, angular_tolerance=1e6)
    assert (tmp_path / "lo.stl").is_file()
    assert (tmp_path / "hi.stl").is_file()
    for bad in (1e-7, 1e7):
        with pytest.raises(
            ValueError, match=rf"^tolerance 必須是有限正數且在 \[1e-06, 1000000\.0\] 範圍內"
        ):
            export_stl(box, tmp_path / "bad.stl", tolerance=bad)
    for bad_ang in (1e-7, 1e7):
        with pytest.raises(
            ValueError,
            match=rf"^angular_tolerance 必須是有限正數且在 \[1e-06, 1000000\.0\] 範圍內",
        ):
            export_stl(box, tmp_path / "bad.stl", angular_tolerance=bad_ang)


class _FakeSTEPWriter:
    """Replace STEPControl_Writer to exercise OCC failure paths."""

    instances: list["_FakeSTEPWriter"] = []

    def __init__(
        self,
        *,
        transfer_status=IFSelect_RetDone,
        write_status=IFSelect_RetDone,
        transfer_raises=None,
        write_raises=None,
        leave_no_file=False,
    ):
        self.transfer_status = transfer_status
        self.write_status = write_status
        self.transfer_raises = transfer_raises
        self.write_raises = write_raises
        self.leave_no_file = leave_no_file
        self.written_paths: list[str] = []
        _FakeSTEPWriter.instances.append(self)

    def Transfer(self, shape, mode):
        if self.transfer_raises is not None:
            raise self.transfer_raises
        return self.transfer_status

    def Write(self, path):
        self.written_paths.append(path)
        if not self.leave_no_file:
            with open(path, "wb") as f:
                f.write(b"FAKE-STEP")
        if self.write_raises is not None:
            raise self.write_raises
        return self.write_status


def _patch_fake_writer(monkeypatch, **kwargs):
    monkeypatch.setattr(
        export_module, "STEPControl_Writer", lambda: _FakeSTEPWriter(**kwargs)
    )
    return _FakeSTEPWriter


def test_step_transfer_reports_failure(tmp_path, monkeypatch):
    box = make_box(5.0, 5.0, 5.0)
    target = tmp_path / "out.step"
    target.write_bytes(b"KEEPME")
    _patch_fake_writer(monkeypatch, transfer_status=IFSelect_RetError)
    with pytest.raises(KernelError, match="OCC 轉換 STEP 沒有回報成功"):
        export_step(box, target)
    assert target.read_bytes() == b"KEEPME"
    assert set(p.name for p in tmp_path.iterdir()) == {"out.step"}


def test_step_transfer_raises_wrapped(tmp_path, monkeypatch):
    box = make_box(5.0, 5.0, 5.0)
    target = tmp_path / "out.step"
    target.write_bytes(b"KEEPME")
    _patch_fake_writer(monkeypatch, transfer_raises=RuntimeError("occ boom"))
    with pytest.raises(KernelError, match="occ boom") as excinfo:
        export_step(box, target)
    assert isinstance(excinfo.value.__cause__, RuntimeError)
    assert target.read_bytes() == b"KEEPME"
    assert set(p.name for p in tmp_path.iterdir()) == {"out.step"}


def test_step_write_reports_failure(tmp_path, monkeypatch):
    box = make_box(5.0, 5.0, 5.0)
    target = tmp_path / "out.step"
    target.write_bytes(b"KEEPME")
    _patch_fake_writer(monkeypatch, write_status=IFSelect_RetError)
    with pytest.raises(KernelError, match="OCC 寫出 STEP 沒有回報成功"):
        export_step(box, target)
    assert target.read_bytes() == b"KEEPME"
    assert set(p.name for p in tmp_path.iterdir()) == {"out.step"}


def test_step_write_raises_wrapped(tmp_path, monkeypatch):
    box = make_box(5.0, 5.0, 5.0)
    target = tmp_path / "out.step"
    target.write_bytes(b"KEEPME")
    _patch_fake_writer(monkeypatch, write_raises=OSError("disk gone"))
    with pytest.raises(KernelError, match="disk gone"):
        export_step(box, target)
    assert target.read_bytes() == b"KEEPME"
    assert set(p.name for p in tmp_path.iterdir()) == {"out.step"}


def test_step_write_produces_empty_file_rejected(tmp_path, monkeypatch):
    """Writer returns Done but creates a zero-byte file must fail cleanly."""
    box = make_box(5.0, 5.0, 5.0)
    target = tmp_path / "out.step"
    _patch_fake_writer(monkeypatch, leave_no_file=True)
    with pytest.raises(KernelError, match="空的") as excinfo:
        export_step(box, target)
    assert not target.exists()
    assert list(tmp_path.iterdir()) == []  # temp file must be cleaned up


def test_step_empty_compound_rejected_before_writer(tmp_path, monkeypatch):
    compound = cadquery.Compound.makeCompound([])
    _patch_fake_writer(monkeypatch)
    _FakeSTEPWriter.instances.clear()
    with pytest.raises(KernelError, match="實體"):
        export_step(compound, tmp_path / "empty.step")
    assert not _FakeSTEPWriter.instances  # writer must never be created
    assert not (tmp_path / "empty.step").exists()


def test_step_rejects_directory(tmp_path):
    target = tmp_path / "folder"
    target.mkdir()
    box = make_box(5.0, 5.0, 5.0)
    with pytest.raises(KernelError, match="資料夾"):
        export_step(box, target)
    assert list(tmp_path.iterdir()) == [target]


def test_step_rejects_illegal_filename(tmp_path):
    box = make_box(5.0, 5.0, 5.0)
    with pytest.raises(KernelError, match=r"ba\?d\*"):
        export_step(box, tmp_path / "ba?d*.step")
    assert list(tmp_path.iterdir()) == []


def test_step_readonly_target_kept_intact(tmp_path):
    target = tmp_path / "out.step"
    target.write_bytes(b"KEEPME")
    os.chmod(target, stat.S_IREAD)
    try:
        box = make_box(5.0, 5.0, 5.0)
        with pytest.raises(KernelError, match="存取被拒") as excinfo:
            export_step(box, target)
        assert isinstance(excinfo.value.__cause__, OSError)
        assert target.read_bytes() == b"KEEPME"
        assert set(p.name for p in tmp_path.iterdir()) == {"out.step"}
    finally:
        os.chmod(target, stat.S_IWRITE)


@pytest.mark.parametrize("export_func", [export_stl, export_step])
def test_export_keyboard_interrupt_propagates(tmp_path, monkeypatch, export_func):
    """Ctrl-C during export must propagate, not be swallowed by cleanup."""
    if export_func is export_stl:
        target = tmp_path / "out.stl"
        target.write_bytes(b"KEEPME")

        def fake_write(self, *args, **kwargs):
            raise KeyboardInterrupt

        monkeypatch.setattr(cadquery.Shape, "exportStl", fake_write)
    else:
        target = tmp_path / "out.step"
        target.write_bytes(b"KEEPME")

        class _KIWriter:
            def Transfer(self, shape, mode):
                return IFSelect_RetDone

            def Write(self, path):
                raise KeyboardInterrupt

        monkeypatch.setattr(export_module, "STEPControl_Writer", lambda: _KIWriter())

    box = make_box(5.0, 5.0, 5.0)
    with pytest.raises(KeyboardInterrupt):
        export_func(box, target)
    assert target.read_bytes() == b"KEEPME"
    leftovers = [
        p.name
        for p in tmp_path.iterdir()
        if p != target and (p.suffix == ".tmp" or p.name != "out")
    ]
    assert all(not name.endswith(".tmp") for name in leftovers)
