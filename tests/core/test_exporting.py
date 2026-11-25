"""Tests for ``shincad.core.exporting`` (unified export entry point)."""

from __future__ import annotations

import math
import os
import stat

import pytest

import shincad.core  # noqa: F401  (import registers built-in feature types)
from shincad.core.document import Part
from shincad.core.exporting import (
    EXPORT_FORMATS,
    ExportError,
    ExportResult,
    export_filter_string,
    export_part,
)
from shincad.core.features import Feature


def build_part() -> Part:
    part = Part(id="p1", name="方塊")
    part.features.append(
        Feature(id="f1", type="box", name="box", params={"dx": 10, "dy": 10, "dz": 10})
    )
    part.rebuild()
    assert part.shape is not None
    return part


def test_export_formats_table():
    assert EXPORT_FORMATS[".stl"] == "STL（網格）"
    assert EXPORT_FORMATS[".step"] == "STEP"
    assert EXPORT_FORMATS[".stp"] == "STEP"
    assert EXPORT_FORMATS[".obj"] == "OBJ（網格）"


def test_export_filter_string_merges_step_extensions():
    text = export_filter_string()
    assert "STEP (*.step *.stp)" in text
    assert "STL（網格） (*.stl)" in text
    assert "OBJ（網格） (*.obj)" in text
    assert text.count(";;") == 2


def test_export_stl(tmp_path):
    part = build_part()
    path = tmp_path / "out.stl"
    export_part(part, str(path))
    data = path.read_bytes()
    assert len(data) >= 84  # binary STL header + triangle count
    tri_count = int.from_bytes(data[80:84], "little")
    assert tri_count >= 12


def test_export_stl_ascii_flag(tmp_path):
    part = build_part()
    path = tmp_path / "out.stl"
    export_part(part, str(path), binary=False)
    head = path.read_text(encoding="utf-8", errors="replace")[:200]
    assert "solid" in head.lower()


def test_export_step_and_stp(tmp_path):
    part = build_part()
    step = tmp_path / "out.step"
    stp = tmp_path / "same.stp"
    export_part(part, str(step))
    export_part(part, str(stp))
    assert step.read_text(encoding="utf-8", errors="replace").upper().startswith("ISO-10303")
    assert stp.read_text(encoding="utf-8", errors="replace").upper().startswith("ISO-10303")


def test_export_uppercase_extension(tmp_path):
    part = build_part()
    path = tmp_path / "out.STL"
    export_part(part, str(path))
    data = path.read_bytes()
    tri_count = int.from_bytes(data[80:84], "little")
    assert tri_count >= 12


def test_export_creates_missing_dirs(tmp_path):
    part = build_part()
    path = tmp_path / "deep" / "dir" / "out.stl"
    export_part(part, str(path))
    assert path.is_file()


def test_export_unknown_extension(tmp_path):
    part = build_part()
    with pytest.raises(ExportError, match="不支援的匯出格式副檔名"):
        export_part(part, str(tmp_path / "out.iges"))
    with pytest.raises(ExportError, match="不支援的匯出格式副檔名"):
        export_part(part, str(tmp_path / "out"))
    assert not (tmp_path / "out.iges").exists()


def test_export_part_without_shape(tmp_path):
    part = Part(id="p1", name="空零件")
    assert part.shape is None
    with pytest.raises(ExportError, match="零件沒有實體可匯出"):
        export_part(part, str(tmp_path / "out.stl"))


def test_export_unknown_option(tmp_path):
    part = build_part()
    with pytest.raises(ExportError, match="不支援的匯出選項"):
        export_part(part, str(tmp_path / "out.stl"), color="red")


def test_export_binary_option_rejected_for_step(tmp_path):
    # binary is declared as STL-only but a wrong-typed value is always rejected.
    part = build_part()
    with pytest.raises(ExportError, match="binary"):
        export_part(part, str(tmp_path / "out.step"), binary="yes")


def test_export_tolerance_validation(tmp_path):
    part = build_part()
    for bad in (0, -1, 1e-7, 1e7, float("nan"), float("inf"), "0.5", True):
        with pytest.raises(
            ExportError, match=r"^tolerance 必須是有限正數"
        ):
            export_part(part, str(tmp_path / "out.stl"), tolerance=bad)
    for bad_angular in (0, -1, 1e-7, 1e7, float("nan"), float("inf"), "0.5", True):
        with pytest.raises(
            ExportError, match=r"^angular_tolerance 必須是有限正數"
        ):
            export_part(part, str(tmp_path / "out.stl"), angular_tolerance=bad_angular)
    assert not list(tmp_path.iterdir())


def test_export_tolerance_forwarded(tmp_path, monkeypatch):
    from shincad.core import exporting

    part = build_part()
    seen = {}

    def fake_export_stl(shape, path, tolerance, angular_tolerance, binary):
        seen.update(
            tolerance=tolerance,
            angular_tolerance=angular_tolerance,
            binary=binary,
        )

    monkeypatch.setattr(exporting.export, "export_stl", fake_export_stl)
    export_part(
        part,
        str(tmp_path / "out.stl"),
        tolerance=0.25,
        angular_tolerance=0.5,
        binary=False,
    )
    assert seen == {"tolerance": 0.25, "angular_tolerance": 0.5, "binary": False}


def test_export_obj_writes_geometry(tmp_path):
    part = build_part()
    path = tmp_path / "out.obj"
    export_part(part, str(path))
    text = path.read_text(encoding="utf-8")
    vertices = [ln for ln in text.splitlines() if ln.startswith("v ")]
    faces = [ln for ln in text.splitlines() if ln.startswith("f ")]
    assert any(ln.startswith("o ") for ln in text.splitlines())
    assert len(vertices) > 0 and len(faces) >= 12
    # indices are 1-based
    max_index = max(
        int(idx) for ln in faces for idx in ln.split()[1:]
    )
    assert max_index == len(vertices)
    xs = [float(ln.split()[1]) for ln in vertices]
    assert math.isclose(min(xs), 0.0, abs_tol=1e-6)


def test_export_dot_only_path(tmp_path):
    part = build_part()
    with pytest.raises(ExportError, match="不支援的匯出格式副檔名"):
        export_part(part, str(tmp_path / "."))


def test_export_part_none_rejected():
    with pytest.raises(ExportError, match="part 是 None"):
        export_part(None, "out.stl")  # type: ignore[arg-type]


def test_export_part_accepts_pathlike(tmp_path):
    part = build_part()
    result = export_part(part, tmp_path / "out.stl")
    assert isinstance(result, ExportResult)
    assert (tmp_path / "out.stl").is_file()


def test_export_result_fields(tmp_path):
    part = build_part()
    path = tmp_path / "out.step"
    result = export_part(part, str(path))
    assert isinstance(result, ExportResult)
    assert result.path == str(path)
    assert result.format == "STEP"
    assert result.warnings == ()


def test_export_result_warnings_feature_error(tmp_path):
    part = Part(id="p1", name="有錯誤的零件")
    part.features.append(
        Feature(id="f1", type="box", name="好的方塊", params={"dx": 10, "dy": 10, "dz": 10})
    )
    part.features.append(
        Feature(id="f2", type="box", name="壞掉的方塊", params={"dx": "x", "dy": 10, "dz": 10})
    )
    result = part.rebuild()
    assert result.errors, "f2 should fail"
    assert part.shape is not None  # 失敗前的形狀仍存在
    path = tmp_path / "warn.stl"
    export = export_part(part, str(path))
    assert any("壞掉的方塊" in w and "重建失敗" in w for w in export.warnings)


def test_export_result_warnings_rollback_bar(tmp_path):
    part = Part(id="p1", name="有回溯棒的零件")
    part.features.append(
        Feature(id="f1", type="box", name="第一個", params={"dx": 10, "dy": 10, "dz": 10})
    )
    part.features.append(
        Feature(id="f2", type="box", name="被捲入回溯棒的", params={"dx": 5, "dy": 5, "dz": 5})
    )
    part.set_rollback(1)
    part.rebuild()
    assert part.shape is not None
    path = tmp_path / "rb.step"
    export = export_part(part, str(path))
    assert len(export.warnings) == 1
    assert "回溯棒" in export.warnings[0]
    assert "第 2 個" in export.warnings[0]


def test_export_rollback_warning_counts_all_rolled_back_features(tmp_path):
    """Four features with rollback bar at 1: one warning mentioning 第 2 個."""
    part = Part(id="p1", name="多特徵回溯")
    for i in range(4):
        part.features.append(
            Feature(
                id=f"f{i + 1}",
                type="box",
                name=f"特徵{i + 1}",
                params={"dx": 2 + i, "dy": 3, "dz": 4},
            )
        )
    part.set_rollback(1)
    part.rebuild()
    assert part.shape is not None
    export = export_part(part, str(tmp_path / "rb.stl"))
    rolled_back = [w for w in export.warnings if "回溯棒" in w]
    assert len(rolled_back) == 1
    assert "第 2 個" in rolled_back[0]
    assert "特徵2" not in rolled_back[0]


def test_export_warnings_error_first_then_rollback(tmp_path):
    part = Part(id="p1", name="錯誤加回溯棒")
    part.features.append(
        Feature(id="f1", type="box", name="好的方塊", params={"dx": 10, "dy": 10, "dz": 10})
    )
    part.features.append(
        Feature(id="f2", type="box", name="壞掉的方塊", params={"dx": "x", "dy": 10, "dz": 10})
    )
    part.features.append(
        Feature(id="f3", type="box", name="回溯棒後的方塊", params={"dx": 5, "dy": 5, "dz": 5})
    )
    part.set_rollback(2)
    result = part.rebuild()
    assert result.errors
    assert part.shape is not None
    export = export_part(part, str(tmp_path / "mixed.step"))
    assert len(export.warnings) == 2
    assert "壞掉的方塊" in export.warnings[0] and "重建失敗" in export.warnings[0]
    assert "回溯棒" in export.warnings[1] and "第 3 個" in export.warnings[1]


def test_export_failure_leaves_no_residue(tmp_path):
    part = build_part()
    target = tmp_path / "out.stl"
    target.write_bytes(b"KEEPME")
    os.chmod(target, stat.S_IREAD)
    try:
        with pytest.raises(ExportError, match="匯出到") as excinfo:
            export_part(part, target)
        assert excinfo.value.__cause__ is not None
        assert str(excinfo.value).count("失敗：") == 1
        assert target.read_bytes() == b"KEEPME"
        assert sorted(p.name for p in tmp_path.iterdir()) == ["out.stl"]
    finally:
        os.chmod(target, stat.S_IWRITE)


@pytest.mark.parametrize("suffix", [".stl", ".step", ".obj"])
def test_export_tolerance_boundary_across_formats(tmp_path, suffix):
    part = build_part()
    ok_path = tmp_path / f"ok{suffix}"
    export_part(part, str(ok_path), tolerance=1e-6, angular_tolerance=1e-6)
    export_part(part, str(tmp_path / f"ok2{suffix}"), tolerance=1e6)
    assert ok_path.is_file() and (tmp_path / f"ok2{suffix}").is_file()
    with pytest.raises(ExportError, match="^tolerance 必須是有限正數"):
        export_part(part, str(tmp_path / f"bad{suffix}"), tolerance=1e-7)
    with pytest.raises(ExportError, match="^angular_tolerance 必須是有限正數"):
        export_part(part, str(tmp_path / f"bad{suffix}"), angular_tolerance=1e7)
    assert not (tmp_path / f"bad{suffix}").exists()


def test_export_core_step_roundtrip(tmp_path):
    part = build_part()
    path = tmp_path / "out.step"
    export_part(part, str(path))
    from shincad.kernel.export import import_step

    imported = import_step(path)
    assert math.isclose(part.shape.Volume(), imported.Volume(), rel_tol=1e-6)
