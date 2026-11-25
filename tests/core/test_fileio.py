"""Tests for ``shincad.core.fileio`` (.shcad save/load)."""

from __future__ import annotations

import json
import math
import warnings
import zipfile

import pytest

import shincad.core  # noqa: F401  (import registers built-in feature types)
from shincad.core.document import Document
from shincad.core.features import Feature
from shincad.core.fileio import (
    FILE_EXTENSION,
    FORMAT_NAME,
    FORMAT_VERSION,
    FileFormatError,
    load_document,
    save_document,
)


def build_document() -> Document:
    doc = Document(name="測試文件")
    part = doc.add_part("零件A")
    part.features.append(
        Feature(
            id=doc.new_id("f"),
            type="box",
            name="box",
            params={"dx": 10, "dy": 20, "dz": 5},
        )
    )
    part.params.set("width", 10)
    return doc


def test_save_creates_zip_with_json(tmp_path):
    doc = build_document()
    path = tmp_path / "project.shcad"
    save_document(doc, path)
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        assert "document.json" in names
        data = json.loads(zf.read("document.json").decode("utf-8"))
    assert data["format"] == FORMAT_NAME == "shincad"
    assert data["version"] == FORMAT_VERSION == 1
    assert "app_version" in data
    assert data["document"] == doc.to_dict()


def test_roundtrip_full_equality_and_rebuild(tmp_path):
    doc = build_document()
    path = tmp_path / "project.shcad"
    save_document(doc, path)
    loaded = load_document(path)
    assert loaded.to_dict() == doc.to_dict()
    assert loaded.name == "測試文件"
    loaded_part = loaded.get_part("part1")
    assert loaded_part.shape is not None
    box_volume = 10 * 20 * 5
    assert abs(loaded_part.shape.Volume() - box_volume) < 1e-6


def test_roundtrip_rich_document(tmp_path):
    """Save/load must preserve features, params, rollback, suppression."""
    doc = Document(name="豐富文件")

    p1 = doc.add_part("盒與回溯")
    p1.features.append(
        Feature(id=doc.new_id("f"), type="box", name="底座", params={"dx": 10, "dy": 20, "dz": 5})
    )
    p1.features.append(
        Feature(id=doc.new_id("f"), type="cylinder", name="裝飾", params={"radius": 1, "height": 1})
    )
    p1.features[1].suppressed = True
    p1.features.append(
        Feature(id=doc.new_id("f"), type="box", name="被捲回", params={"dx": 2, "dy": 2, "dz": 2})
    )
    p1.set_rollback(2)  # rollback bar not at the end

    p2 = doc.add_part("運算式")
    p2.params.set("width", 3)
    p2.features.append(
        Feature(
            id=doc.new_id("f"),
            type="cylinder",
            name="圓柱",
            params={"radius": "width * 2", "height": 10},
        )
    )
    p2.features.append(
        Feature(id=doc.new_id("f"), type="box", name="壞特徵", params={"dx": "x", "dy": 10, "dz": 10})
    )

    p3 = doc.add_part("切削")
    p3.features.append(
        Feature(id=doc.new_id("f"), type="box", name="方塊", params={"dx": 10, "dy": 10, "dz": 10})
    )
    p3.features.append(
        Feature(
            id=doc.new_id("f"),
            type="cylinder",
            name="孔",
            params={"radius": 2, "height": 30, "mode": "cut", "x": 5, "y": 5},
        )
    )

    doc.add_part("空零件")  # no features, shape stays None
    doc.rebuild_all()

    path = tmp_path / "rich.shcad"
    save_document(doc, path)
    loaded = load_document(path)
    assert loaded.to_dict() == doc.to_dict()
    loaded.rebuild_all()

    p1_l, p2_l, p3_l, p4_l = loaded.parts
    assert [f.id for f in p1_l.features] == [f.id for f in p1.features]
    assert p1_l.rollback == 2
    assert [p1_l.statuses[f.id].state for f in p1_l.features] == [
        "ok",
        "suppressed",
        "rolled_back",
    ]
    assert math.isclose(p1_l.shape.Volume(), 1000.0, rel_tol=1e-6)  # 10*20*5

    assert p2_l.statuses[p2_l.features[0].id].state == "ok"
    assert p2_l.statuses[p2_l.features[1].id].state == "error"
    assert p2_l.shape is not None  # error feature keeps the previous shape
    assert math.isclose(p2_l.shape.Volume(), 360 * math.pi, rel_tol=1e-6)

    assert math.isclose(p3_l.shape.Volume(), 1000 - 40 * math.pi, rel_tol=1e-6)

    assert p4_l.shape is None and not p4_l.features

    # Save again and confirm the roundtrip is stable.
    save_document(doc, path)
    reloaded = load_document(path)
    assert reloaded.to_dict() == doc.to_dict()


def test_save_creates_missing_dirs(tmp_path):
    doc = build_document()
    path = tmp_path / "a" / "b" / "project.shcad"
    save_document(doc, path)
    assert path.is_file()


def test_save_no_extension_change(tmp_path):
    doc = build_document()
    other = tmp_path / "plainname"
    save_document(doc, other)
    assert other.is_file()
    with zipfile.ZipFile(other) as zf:
        assert "document.json" in zf.namelist()


def test_load_missing_file(tmp_path):
    with pytest.raises(FileFormatError, match="找不到專案檔"):
        load_document(tmp_path / "nope.shcad")


def test_load_non_zip_file(tmp_path):
    path = tmp_path / "bad.shcad"
    path.write_text("I am not a zip", encoding="utf-8")
    with pytest.raises(FileFormatError, match="不是合法的 zip"):
        load_document(path)


def test_load_zip_without_document_json(tmp_path):
    path = tmp_path / "empty.shcad"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("other.txt", "junk")
    with pytest.raises(FileFormatError, match="document.json"):
        load_document(path)


def test_load_bad_json(tmp_path):
    path = tmp_path / "badjson.shcad"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("document.json", "{not json")
    with pytest.raises(FileFormatError, match="JSON"):
        load_document(path)


def test_load_json_top_level_not_object(tmp_path):
    path = tmp_path / "list.shcad"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("document.json", "[1, 2, 3]")
    with pytest.raises(FileFormatError, match="物件"):
        load_document(path)


def test_load_wrong_format_name(tmp_path):
    path = tmp_path / "wrong.shcad"
    payload = {"format": "othercad", "version": 1, "document": {}}
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("document.json", json.dumps(payload))
    with pytest.raises(FileFormatError, match="不支援的檔案格式"):
        load_document(path)


def test_load_missing_version(tmp_path):
    path = tmp_path / "noversion.shcad"
    payload = {"format": FORMAT_NAME, "document": Document().to_dict()}
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("document.json", json.dumps(payload))
    with pytest.raises(FileFormatError, match="版本"):
        load_document(path)


def test_load_version_not_int_rejected(tmp_path):
    """Version must be an int; True (a bool) and floats are rejected."""
    for version in (True, 1.5, "1"):
        path = tmp_path / f"ver_{type(version).__name__}.shcad"
        payload = {"format": FORMAT_NAME, "version": version, "document": Document().to_dict()}
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("document.json", json.dumps(payload))
        with pytest.raises(FileFormatError, match="版本欄位無效"):
            load_document(path)


def test_load_missing_document(tmp_path):
    path = tmp_path / "nodoc.shcad"
    payload = {"format": FORMAT_NAME, "version": FORMAT_VERSION}
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("document.json", json.dumps(payload))
    with pytest.raises(FileFormatError, match="document"):
        load_document(path)


def test_load_newer_version(tmp_path):
    path = tmp_path / "newer.shcad"
    payload = {
        "format": FORMAT_NAME,
        "version": FORMAT_VERSION + 1,
        "document": {},
    }
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("document.json", json.dumps(payload))
    with pytest.raises(FileFormatError, match="更新軟體"):
        load_document(path)


def test_load_older_version_migrate_called(tmp_path, monkeypatch):
    """Version < current must run _migrate; version == current must not."""
    from shincad.core import fileio

    for format_version, expect_call in ((1, False), (0, True)):
        path = tmp_path / f"older_{format_version}.shcad"
        payload = {
            "format": FORMAT_NAME,
            "version": format_version,
            "document": build_document().to_dict(),
        }
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("document.json", json.dumps(payload))
        calls: list[dict] = []

        def fake_migrate(data):
            calls.append(data)
            return data

        monkeypatch.setattr(fileio, "_migrate", fake_migrate)
        loaded = load_document(path)
        assert len(calls) == (1 if expect_call else 0)
        assert loaded.name == "測試文件"


def test_migrate_function_exists():
    from shincad.core import fileio

    data = {"format": FORMAT_NAME, "version": 1, "document": {"parts": []}}
    migrated = fileio._migrate(data)
    assert migrated is data


def test_load_bad_document_record_wrapped(tmp_path):
    path = tmp_path / "baddoc.shcad"
    payload = {
        "format": FORMAT_NAME,
        "version": FORMAT_VERSION,
        "document": {"parts": [{"id": "p1"}]},  # missing name -> ValueError
    }
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("document.json", json.dumps(payload))
    with pytest.raises(FileFormatError, match="無法解讀"):
        load_document(path)


def test_zip_bomb_guard(tmp_path, monkeypatch):
    from shincad.core import fileio

    path = tmp_path / "bomb.shcad"
    big_text = "x" * (50_000)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("document.json", big_text)
    monkeypatch.setattr(fileio, "MAX_MEMBER_BYTES", 1000)
    with pytest.raises(FileFormatError, match="超過上限"):
        load_document(path)


def _make_valid_shcad(tmp_path, name="base.shcad"):
    path = tmp_path / name
    save_document(build_document(), path)
    return path


def test_load_corrupt_payload_various_offsets(tmp_path):
    """Byte flips inside the compressed payload must all fail cleanly."""
    for seed in range(50):
        path = _make_valid_shcad(tmp_path, name=f"corrupt_{seed}.shcad")
        blob = bytearray(path.read_bytes())
        # 找出 local file header 的資料區，翻轉檔案中段附近的一個位元。
        start = blob.find(b"PK\x03\x04") + 30
        end = blob.rfind(b"PK\x01\x02")
        mid = start + (end - start) * (seed + 1) // 51
        mid = min(max(mid, start), max(end - 1, start))
        blob[mid] ^= 0x5A
        path.write_bytes(bytes(blob))
        with pytest.raises(FileFormatError, match="無法開啟專案檔"):
            load_document(path)


def test_load_encrypted_zip_rejected(tmp_path):
    path = tmp_path / "encrypted.shcad"
    payload = json.dumps(
        {
            "format": FORMAT_NAME,
            "version": FORMAT_VERSION,
            "document": build_document().to_dict(),
        }
    ).encode("utf-8")
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("document.json", payload)
    raw = bytearray(path.read_bytes())
    # 把 local header（PK\x03\x04 之後 +6）的 general purpose bit 0 設為加密；
    # central directory（PK\x01\x02 之後 +8）也要同步設定。
    local = raw.find(b"PK\x03\x04") + 6
    raw[local] |= 0x01
    central = raw.find(b"PK\x01\x02") + 8
    raw[central] |= 0x01
    path.write_bytes(bytes(raw))
    with pytest.raises(FileFormatError, match="無法開啟專案檔"):
        load_document(path)


def test_load_duplicate_document_member_rejected(tmp_path):
    path = tmp_path / "dupe.shcad"
    payload = {
        "format": FORMAT_NAME,
        "version": FORMAT_VERSION,
        "document": Document(name="第一份").to_dict(),
    }
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)  # zipfile 會抱怨重複名稱，屬預期
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("document.json", json.dumps(payload))
            zf.writestr("document.json", json.dumps(payload))
    with pytest.raises(FileFormatError, match="重複") as excinfo:
        load_document(path)
    assert "dupe.shcad" in str(excinfo.value)
    assert "document.json 有 2 個重複成員" in str(excinfo.value)


def test_load_deeply_nested_json_rejected(tmp_path):
    path = tmp_path / "deep.shcad"
    evil = "[" * 5000 + "]" * 5000
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("document.json", evil)
    with pytest.raises(FileFormatError, match="無法開啟專案檔"):
        load_document(path)


def test_load_truncated_zip_rejected(tmp_path):
    good = _make_valid_shcad(tmp_path)
    blob = good.read_bytes()
    truncated = tmp_path / "truncated.shcad"
    truncated.write_bytes(blob[: len(blob) // 2])
    with pytest.raises(FileFormatError, match="無法開啟專案檔"):
        load_document(truncated)


def test_load_unknown_older_version_rejected(tmp_path):
    path = tmp_path / "v0.shcad"
    payload = {"format": FORMAT_NAME, "version": 0, "document": {}}
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("document.json", json.dumps(payload))
    with pytest.raises(FileFormatError, match="無法開啟專案檔") as excinfo:
        load_document(path)
    assert "移轉" in str(excinfo.value)
    assert "v0.shcad" in str(excinfo.value)


def test_save_overwrites_existing_file(tmp_path):
    doc = build_document()
    path = tmp_path / "project.shcad"
    path.write_bytes(b"OLD CONTENT")
    save_document(doc, path)
    with zipfile.ZipFile(path) as zf:
        assert "document.json" in zf.namelist()
    leftovers = [p.name for p in tmp_path.iterdir()]
    assert leftovers == ["project.shcad"]


def test_save_failure_wraps_oserror(tmp_path, monkeypatch):
    doc = build_document()
    path = tmp_path / "new.shcad"

    from shincad.core import fileio

    def broken_fsync(fd):
        raise OSError("磁碟故障")

    monkeypatch.setattr(fileio.os, "fsync", broken_fsync)
    with pytest.raises(FileFormatError, match="無法儲存專案檔") as excinfo:
        save_document(doc, path)
    assert isinstance(excinfo.value.__cause__, OSError)
    assert "new.shcad" in str(excinfo.value)
    leftovers = [p.name for p in tmp_path.iterdir()]
    assert all(not name.endswith(".tmp") for name in leftovers)


def test_save_failure_leaves_original_intact(tmp_path, monkeypatch):
    doc = build_document()
    path = tmp_path / "project.shcad"
    save_document(doc, path)
    original_bytes = path.read_bytes()

    from shincad.core import fileio

    def broken_replace(src, dst):
        raise OSError("磁碟故障")

    monkeypatch.setattr(fileio.os, "replace", broken_replace)
    with pytest.raises(FileFormatError, match="無法儲存專案檔") as excinfo:
        save_document(doc, path)
    assert isinstance(excinfo.value.__cause__, OSError)
    assert path.read_bytes() == original_bytes
    leftovers = [p.name for p in tmp_path.iterdir()]
    assert all(not name.endswith(".tmp") for name in leftovers)


def test_save_parent_path_is_file(tmp_path):
    doc = build_document()
    blocker = tmp_path / "blocker"
    blocker.write_bytes(b"")
    with pytest.raises(FileFormatError, match="無法儲存專案檔") as excinfo:
        save_document(doc, blocker / "project.shcad")
    assert isinstance(excinfo.value.__cause__, OSError)


def test_save_temp_file_creation_fails(tmp_path, monkeypatch):
    """If the temp file cannot even be created, save fails cleanly."""
    doc = build_document()
    path = tmp_path / "nope.shcad"

    from shincad.core import fileio

    def broken_temp(*args, **kwargs):
        raise PermissionError("[Errno 13] 權限被拒")

    monkeypatch.setattr(fileio.tempfile, "NamedTemporaryFile", broken_temp)
    with pytest.raises(FileFormatError, match="無法儲存專案檔") as excinfo:
        save_document(doc, path)
    assert isinstance(excinfo.value.__cause__, PermissionError)
    assert "nope.shcad" in str(excinfo.value)
    assert list(tmp_path.iterdir()) == []


def test_save_target_path_is_dir(tmp_path):
    doc = build_document()
    target = tmp_path / "folder"
    target.mkdir()
    with pytest.raises(FileFormatError) as excinfo:
        save_document(doc, target)
    assert isinstance(excinfo.value.__cause__, OSError)
    assert "folder" in str(excinfo.value)


def test_save_unsupported_compression_member_rejected(tmp_path):
    """A zip member with an unknown compression method must fail cleanly."""
    doc = build_document()
    path = tmp_path / "badcomp.shcad"
    save_document(doc, path)
    raw = bytearray(path.read_bytes())
    # local file header 的 compression method 欄位在 PK\x03\x04 +8；
    # central directory 對應欄位在 PK\x01\x02 +10。兩處都要改成 99。
    local = raw.find(b"PK\x03\x04") + 8
    central = raw.find(b"PK\x01\x02") + 10
    raw[local] = 99
    raw[central] = 99
    path.write_bytes(bytes(raw))
    with pytest.raises(FileFormatError, match="無法開啟專案檔"):
        load_document(path)


def test_constants():
    assert FILE_EXTENSION == ".shcad"
    assert FORMAT_NAME == "shincad"
    assert FORMAT_VERSION == 1
