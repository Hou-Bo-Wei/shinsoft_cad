"""Tests for ``shincad.kernel.export.export_obj``."""

from __future__ import annotations

import math
import os
import stat

from pathlib import Path

import numpy as np
import pytest

import shincad.kernel.export as export_module
from shincad.kernel.errors import KernelError
from shincad.kernel.export import export_obj
from shincad.kernel.mesh import tessellate
from shincad.kernel.primitives import make_box, make_cylinder


def read_obj(path):
    vertices = []
    faces = []
    object_names = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0] == "v":
            vertices.append([float(x) for x in parts[1:4]])
        elif parts[0] == "f":
            faces.append([int(x) for x in parts[1:4]])
        elif parts[0] == "o":
            object_names += 1
    return np.array(vertices), np.array(faces), object_names


def test_export_obj_box(tmp_path):
    shape = make_box(10.0, 20.0, 30.0)
    path = tmp_path / "box.obj"
    export_obj(shape, path)
    vertices, faces, object_names = read_obj(path)
    assert object_names == 1
    assert vertices.shape[1] == 3 and faces.shape[1] == 3
    assert len(faces) >= 12
    assert np.isclose(vertices[:, 0].min(), 0.0, atol=1e-6)
    assert np.isclose(vertices[:, 0].max(), 10.0, atol=1e-6)
    assert np.isclose(vertices[:, 2].max(), 30.0, atol=1e-6)
    # 1-based indices, referencing exactly the vertex list
    assert faces.min() == 1
    assert faces.max() == len(vertices)


def test_export_obj_matches_tessellate(tmp_path):
    fine = make_cylinder(3.0, 10.0, center=(1.0, 2.0, 3.0), axis="z")
    # export_obj 會在匯出前複製形狀；對照組用複製後的形狀網格化才公平。
    vertices, triangles = tessellate(fine.copy(mesh=False), 0.05, 0.05)
    path = tmp_path / "cyl.obj"
    export_obj(fine, path, tolerance=0.05, angular_tolerance=0.05)
    obj_vertices, obj_faces, _ = read_obj(path)
    assert obj_vertices.shape == vertices.shape
    assert obj_faces.shape == triangles.shape
    assert np.allclose(obj_vertices, vertices, atol=1e-9)
    assert np.array_equal(obj_faces, triangles + 1)


def test_export_obj_creates_missing_dirs(tmp_path):
    shape = make_box(5.0, 5.0, 5.0)
    path = tmp_path / "deep" / "nested" / "box.obj"
    export_obj(shape, path)
    assert path.is_file()


def test_export_obj_ignores_stale_cache_fine_then_coarse(tmp_path):
    """Coarse re-export must never inherit the fine mesh from the cache."""
    shape = make_cylinder(3.0, 10.0)
    fine_path = tmp_path / "fine.obj"
    coarse_path = tmp_path / "coarse.obj"

    export_obj(shape, fine_path, tolerance=0.02, angular_tolerance=0.02)
    _, fine_faces, _ = read_obj(fine_path)

    export_obj(shape, coarse_path, tolerance=2.0, angular_tolerance=2.0)
    _, coarse_faces, _ = read_obj(coarse_path)
    assert len(coarse_faces) < len(fine_faces)

    # 同一物件再匯出一次細網格，結果必須跟第一次一致（沒有被污染）。
    again_path = tmp_path / "again.obj"
    export_obj(shape, again_path, tolerance=0.02, angular_tolerance=0.02)
    _, again_faces, _ = read_obj(again_path)
    assert len(again_faces) == len(fine_faces)


def test_export_obj_uses_fresh_copy_each_call(tmp_path):
    """The OBJ writer must not trust triangulation cached on the shape."""
    shape = make_cylinder(3.0, 10.0)
    tessellate(shape, 0.02, 0.02)  # 故意在原物件上留下細網格快取
    coarse_path = tmp_path / "coarse.obj"
    export_obj(shape, coarse_path, tolerance=2.0, angular_tolerance=2.0)
    _, coarse_faces, _ = read_obj(coarse_path)

    fresh = make_cylinder(3.0, 10.0)
    fresh_path = tmp_path / "fresh.obj"
    export_obj(fresh, fresh_path, tolerance=2.0, angular_tolerance=2.0)
    _, fresh_faces, _ = read_obj(fresh_path)
    assert len(coarse_faces) == len(fresh_faces)


def test_export_obj_lf_line_endings(tmp_path):
    shape = make_box(10.0, 10.0, 10.0)
    path = tmp_path / "box.obj"
    export_obj(shape, path)
    raw = path.read_bytes()
    assert b"\r" not in raw
    assert raw.endswith(b"\n")


def test_export_obj_rejects_directory(tmp_path):
    target = tmp_path / "folder"
    target.mkdir()
    with pytest.raises(KernelError, match="資料夾"):
        export_obj(make_box(5.0, 5.0, 5.0), target)
    assert list(tmp_path.iterdir()) == [target]


def test_export_obj_rejects_illegal_filename(tmp_path):
    with pytest.raises(KernelError, match=r"ba\?d\*"):
        export_obj(make_box(5.0, 5.0, 5.0), tmp_path / "ba?d*.obj")
    assert list(tmp_path.iterdir()) == []


def test_export_obj_empty_compound_rejected(tmp_path):
    import cadquery

    target = tmp_path / "empty.obj"
    with pytest.raises(KernelError, match="實體"):
        export_obj(cadquery.Compound.makeCompound([]), target)
    assert not target.exists()
    assert list(tmp_path.glob("*.tmp")) == []


def test_export_obj_readonly_target_kept_intact(tmp_path):
    target = tmp_path / "out.obj"
    target.write_bytes(b"# KEEPME")
    os.chmod(target, stat.S_IREAD)
    try:
        with pytest.raises(KernelError, match="存取被拒") as excinfo:
            export_obj(make_box(5.0, 5.0, 5.0), target)
        assert isinstance(excinfo.value.__cause__, OSError)
        assert target.read_bytes() == b"# KEEPME"
        assert set(p.name for p in tmp_path.iterdir()) == {"out.obj"}
    finally:
        os.chmod(target, stat.S_IWRITE)


def test_export_obj_tessellate_raises_wrapped(tmp_path, monkeypatch):
    target = tmp_path / "out.obj"
    target.write_bytes(b"# KEEPME")
    shape = make_box(5.0, 5.0, 5.0)

    def broken_tessellate(shape, tol, ang):
        raise RuntimeError("tess boom")

    monkeypatch.setattr(export_module, "tessellate", broken_tessellate)
    with pytest.raises(KernelError, match="tess boom") as excinfo:
        export_obj(shape, target)
    assert isinstance(excinfo.value.__cause__, RuntimeError)
    assert target.read_bytes() == b"# KEEPME"
    assert set(p.name for p in tmp_path.iterdir()) == {"out.obj"}


def test_export_obj_zero_triangles_rejected(tmp_path, monkeypatch):
    target = tmp_path / "out.obj"
    target.write_bytes(b"# KEEPME")
    shape = make_box(5.0, 5.0, 5.0)
    monkeypatch.setattr(export_module, "tessellate", lambda s, t, a: (np.zeros((0, 3)), np.zeros((0, 3), dtype=int)))
    with pytest.raises(KernelError, match="三角形"):
        export_obj(shape, target)
    assert target.read_bytes() == b"# KEEPME"
    assert set(p.name for p in tmp_path.iterdir()) == {"out.obj"}


def test_export_obj_write_text_fails_no_residue(tmp_path, monkeypatch):
    """If the final text write fails, no temp file may remain."""
    target = tmp_path / "out.obj"
    target.write_bytes(b"# KEEPME")
    shape = make_box(5.0, 5.0, 5.0)
    original_write_text = Path.write_text

    def broken_write_text(self, data, encoding=None, errors=None, newline=None):
        raise PermissionError("[Errno 13] Permission denied")

    monkeypatch.setattr(Path, "write_text", broken_write_text)
    with pytest.raises(KernelError, match="Permission denied") as excinfo:
        export_obj(shape, target)
    assert isinstance(excinfo.value.__cause__, PermissionError)
    assert target.read_bytes() == b"# KEEPME"
    assert set(p.name for p in tmp_path.iterdir()) == {"out.obj"}
    assert original_write_text is not None  # monkeypatch restores in teardown


def test_export_obj_tolerance_changes_triangles_only_with_fine_tol(tmp_path):
    """tolerance=0.5 与 0.1 在圓柱上結果相同；0.001 必須更細。"""
    shape = make_cylinder(3.0, 10.0)

    def count(tol):
        path = tmp_path / f"cyl_{tol}.obj"
        export_obj(shape, path, tolerance=tol, angular_tolerance=0.5)
        _, faces, _ = read_obj(path)
        return len(faces)

    coarse, mid, fine = count(0.5), count(0.1), count(0.001)
    assert coarse == mid  # 0.5→0.1 不再變細（避免假「敏感」）
    assert fine > mid


def test_export_obj_angular_tolerance_changes_triangles(tmp_path):
    shape = make_cylinder(3.0, 10.0)
    counts = {}
    for ang in (0.1, 1.0, 2.0):
        path = tmp_path / f"cyl_{ang}.obj"
        export_obj(shape, path, tolerance=0.5, angular_tolerance=ang)
        _, faces, _ = read_obj(path)
        counts[ang] = len(faces)
    assert counts[0.1] > counts[1.0] > counts[2.0]


def test_export_obj_tolerance_boundary_accepted_and_rejected(tmp_path):
    box = make_box(5.0, 5.0, 5.0)
    export_obj(box, tmp_path / "lo.obj", tolerance=1e-6, angular_tolerance=1e-6)
    export_obj(box, tmp_path / "hi.obj", tolerance=1e6, angular_tolerance=1e6)
    assert (tmp_path / "lo.obj").is_file()
    assert (tmp_path / "hi.obj").is_file()
    for bad in (1e-7, 1e7):
        with pytest.raises(
            ValueError,
            match=rf"^tolerance 必須是有限正數且在 \[1e-06, 1000000\.0\] 範圍內",
        ):
            export_obj(box, tmp_path / "bad.obj", tolerance=bad)
    for bad_ang in (1e-7, 1e7):
        with pytest.raises(
            ValueError,
            match=rf"^angular_tolerance 必須是有限正數且在 \[1e-06, 1000000\.0\] 範圍內",
        ):
            export_obj(box, tmp_path / "bad.obj", angular_tolerance=bad_ang)


def test_export_obj_invalid_tolerance(tmp_path):
    shape = make_box(5.0, 5.0, 5.0)
    for bad in (0.0, -1.0, float("nan"), float("inf"), "0.1", True):
        with pytest.raises(ValueError, match="tolerance"):
            export_obj(shape, tmp_path / "bad.obj", tolerance=bad)
    with pytest.raises(ValueError, match="angular_tolerance"):
        export_obj(shape, tmp_path / "bad2.obj", angular_tolerance=0.0)
    assert not list(tmp_path.iterdir())


def test_export_obj_face_normals_point_outward(tmp_path):
    """Winding of a known facet implies an outward normal for a translated box."""
    shape = make_box(10.0, 10.0, 10.0)
    path = tmp_path / "box.obj"
    export_obj(shape, path)
    vertices, faces, _ = read_obj(path)
    # Every triangle's normal must point away from the centroid (convex body).
    centroid = vertices.mean(axis=0)
    for tri in faces:
        a, b, c = vertices[tri - 1]
        normal = np.cross(b - a, c - a)
        normal_len = np.linalg.norm(normal)
        assert normal_len > 1e-12
        outward = (a + b + c) / 3 - centroid
        assert float(np.dot(normal, outward)) > 0


def test_export_obj_triangle_soup_volume_and_planes(tmp_path):
    """OCC keeps per-face vertex copies, so the mesh is a triangle soup.

    Consistency is asserted via winding (outward normals) and the signed
    volume of the soup, not via globally shared edges.
    """
    shape = make_box(10.0, 10.0, 10.0)
    path = tmp_path / "box.obj"
    export_obj(shape, path)
    vertices, faces, _ = read_obj(path)
    # Split triangles into groups by their supporting plane (normal, offset).
    planes: dict[tuple, list[int]] = {}
    for i, tri in enumerate(faces):
        a, b, c = vertices[tri - 1]
        n = np.cross(b - a, c - a)
        n = n / np.linalg.norm(n)
        key = (
            tuple(np.round(n, 6)),
            round(float(np.dot(n, a)), 6),
        )
        planes.setdefault(key, []).append(i)
    assert len(planes) == 6  # box: exactly six planar groups
    # Signed volume of a consistently wound closed triangle soup.
    vol = 0.0
    for tri in faces:
        a, b, c = vertices[tri - 1]
        vol += float(np.dot(a, np.cross(b, c))) / 6.0
    assert math.isclose(abs(vol), 1000.0, rel_tol=1e-6)
