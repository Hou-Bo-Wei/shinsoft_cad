import struct
import math

import pytest

from shincad.kernel.export import export_step, export_stl, import_step
from shincad.kernel.primitives import make_box


def test_binary_stl(tmp_path):
    box = make_box(10.0, 20.0, 30.0)
    path = tmp_path / "out.stl"
    export_stl(box, path)
    data = path.read_bytes()
    tri_count = struct.unpack("<I", data[80:84])[0]
    assert len(data) == 84 + 50 * tri_count
    assert tri_count >= 12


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


def test_export_creates_missing_dirs(tmp_path):
    box = make_box(5.0, 5.0, 5.0)
    stl_path = tmp_path / "a" / "b" / "out.stl"
    step_path = tmp_path / "c" / "d" / "out.step"
    export_stl(box, stl_path)
    export_step(box, step_path)
    assert stl_path.exists()
    assert step_path.exists()
