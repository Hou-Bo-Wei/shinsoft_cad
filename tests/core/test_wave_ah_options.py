"""Wave AH: system options persistence, shortcut table, gesture directions, recent files, thumbnails, autosave / recovery."""

from __future__ import annotations

import json
import os
import time
import zipfile

import pytest

from shincad.core.autosave import RecoveryStore, pid_alive
from shincad.core.document import Document
from shincad.core.fileio import load_document, save_document
from shincad.core.options import (
    DEFAULT_GESTURES,
    OptionsError,
    OptionsStore,
    SystemOptions,
    app_options,
    reset_app_options,
)
from shincad.core.recent import RecentFiles, kind_of_path
from shincad.core.session import Session
from shincad.core.shortcuts import ShortcutTable, canonical_sequence, gesture_direction, gesture_directions
from shincad.core.thumbnail import attach_thumbnail, read_thumbnail

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 40


# -- options -------------------------------------------------------------------------------------


def test_options_defaults_validate_and_persist(tmp_path):
    store = OptionsStore(tmp_path / "options.json")
    assert store.options.autosave_minutes == 10 and store.options.language == "zh-TW"
    store.apply({"background_top": "#112233", "autosave_minutes": 3, "view_animation_ms": 800, "shortcuts": {"fillet": ["Ctrl+F"]}})
    again = OptionsStore(tmp_path / "options.json")
    assert again.options.background_top == "#112233" and again.options.autosave_minutes == 3
    assert again.options.shortcuts == {"fillet": ["Ctrl+F"]}


def test_invalid_option_changes_nothing(tmp_path):
    store = OptionsStore(tmp_path / "o.json")
    before = store.options.to_dict()
    for bad in ({"background_top": "red"}, {"autosave_minutes": 0}, {"grid_spacing": -1}, {"nonsense": 1}, {"language": "en"}, {"gestures": {"part": {"mode": 5}}}):
        with pytest.raises(OptionsError):
            store.apply(bad)
    assert store.options.to_dict() == before
    with pytest.raises(OptionsError):
        # a good value next to a bad one must not be applied either
        store.apply({"autosave_minutes": 5, "hover_color": "xx"})
    assert store.options.autosave_minutes == 10


def test_damaged_options_file_is_survivable(tmp_path):
    path = tmp_path / "o.json"
    path.write_text("{ not json", encoding="utf-8")
    assert OptionsStore(path).options == SystemOptions()
    path.write_text(json.dumps({"options": {"autosave_minutes": 7, "hover_color": "bad", "unknown": 1}}), encoding="utf-8")
    options = OptionsStore(path).options
    assert options.autosave_minutes == 7 and options.hover_color == SystemOptions().hover_color


def test_listeners_hear_changes(tmp_path):
    store = OptionsStore(tmp_path / "o.json")
    seen = []
    store.add_listener(lambda o: seen.append(o.select_color))
    store.apply({"select_color": "#00ff00"})
    assert seen == ["#00FF00"]


def test_app_options_follow_the_data_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("SHINCAD_DATA_DIR", str(tmp_path / "a"))
    reset_app_options()
    app_options().apply({"recent_max": 3})
    monkeypatch.setenv("SHINCAD_DATA_DIR", str(tmp_path / "b"))
    assert app_options().options.recent_max == 10
    monkeypatch.setenv("SHINCAD_DATA_DIR", str(tmp_path / "a"))
    assert app_options().options.recent_max == 3
    reset_app_options()


def test_gesture_and_toolbar_defaults_merge(tmp_path):
    options = SystemOptions()
    assert options.gestures_for("part")["bindings"]["up"] == DEFAULT_GESTURES["part"]["bindings"]["up"]
    options.update({"gestures": {"part": {"mode": 8, "bindings": {"up": "hole"}}}})
    merged = options.gestures_for("part")
    assert merged["mode"] == 8 and merged["bindings"]["up"] == "hole" and merged["bindings"]["right"] == "fillet"
    assert options.s_toolbar_for("sketch")[0] == "sketch.select"
    options.update({"s_toolbar": {"sketch": ["sketch.line"]}})
    assert options.s_toolbar_for("sketch") == ["sketch.line"]


# -- shortcuts ---------------------------------------------------------------------------------


def test_canonical_sequences():
    assert canonical_sequence("ctrl+shift+s") == "Ctrl+Shift+S"
    assert canonical_sequence("shift+ctrl+f5") == "Ctrl+Shift+F5"
    assert canonical_sequence("del") == "Del" and canonical_sequence("escape") == "Esc"
    assert canonical_sequence("Ctrl++") == "Ctrl++"
    assert canonical_sequence("") == ""
    for bad in ("ctrl+", "ctrl+shift", "foo bar"):
        with pytest.raises(ValueError):
            canonical_sequence(bad)


def test_shortcut_conflicts_assign_clear_reset():
    table = ShortcutTable({"save": ["Ctrl+S"], "fillet": ["F"], "open": ["Ctrl+O"]}, {"open": ["ctrl+shift+o"]})
    assert table.sequences("open") == ["Ctrl+Shift+O"] and table.is_custom("open")
    assert table.conflicts("fillet", "ctrl+s") == ["save"]
    with pytest.raises(ValueError, match="save"):
        table.assign("fillet", "Ctrl+S")
    assert table.sequences("fillet") == ["F"]  # nothing changed
    assert table.assign("fillet", "ctrl+s", take_over=True) == ["save"]
    assert table.sequences("save") == [] and table.sequences("fillet") == ["Ctrl+S"]
    table.clear("fillet")
    assert table.sequences("fillet") == []
    table.reset("fillet")
    assert table.sequences("fillet") == ["F"]
    assert table.custom_entries() == {"open": ["Ctrl+Shift+O"], "save": []}
    table.reset()
    assert table.custom_entries() == {}


def test_gesture_directions():
    assert gesture_direction(0, -50) == "up" and gesture_direction(0, 50) == "down"
    assert gesture_direction(50, 3) == "right" and gesture_direction(-50, -3) == "left"
    assert gesture_direction(30, -30, 4) in ("up", "right")
    assert gesture_direction(40, -40, 8) == "up_right" and gesture_direction(-40, 40, 8) == "down_left"
    assert gesture_direction(5, 5) is None  # shorter than the threshold
    assert gesture_directions(8)[0] == "up" and len(gesture_directions(4)) == 4
    with pytest.raises(ValueError):
        gesture_directions(6)


# -- recent files + thumbnails ---------------------------------------------------------------------


def _part(tmp_path, name="a.shcad"):
    document = Document(name="d")
    Session(document).execute("part_create", {"name": "A"})
    path = tmp_path / name
    save_document(document, path)
    return path


def test_recent_files_order_dedupe_limit_and_restart(tmp_path):
    recent = RecentFiles(tmp_path / "recent.json", limit=3)
    files = [_part(tmp_path, f"f{i}.shcad") for i in range(5)]
    for index, file in enumerate(files):
        recent.add(file, when=100 + index)
    assert [e.name for e in recent.entries] == ["f4.shcad", "f3.shcad", "f2.shcad"]
    recent.add(files[2], when=500)
    assert [e.name for e in recent.entries][0] == "f2.shcad" and len(recent.entries) == 3
    recent.add(tmp_path / "notes.txt")  # not a ShinCAD file
    assert all(e.name.startswith("f") for e in recent.entries)
    assert [e.name for e in RecentFiles(tmp_path / "recent.json", limit=3).entries] == [e.name for e in recent.entries]
    files[4].unlink()
    assert "f4.shcad" not in [e.name for e in recent.existing()]
    assert kind_of_path("x.SHASM") == "assembly" and kind_of_path("x.shdrw") == "drawing" and kind_of_path("x.stp") == "other"
    recent.set_limit(1)
    assert len(recent.entries) == 1
    recent.clear()
    assert recent.entries == []


def test_thumbnail_roundtrip_keeps_the_document(tmp_path):
    path = _part(tmp_path)
    assert read_thumbnail(path) is None
    assert attach_thumbnail(path, PNG)
    assert read_thumbnail(path) == PNG
    loaded = load_document(path)  # the extra member does not disturb loading
    assert loaded.parts[0].name == "A"
    assert attach_thumbnail(path, PNG + b"x") and read_thumbnail(path) == PNG + b"x"
    with zipfile.ZipFile(path) as archive:
        assert sorted(archive.namelist()) == ["document.json", "thumbnail.png"]
    assert not attach_thumbnail(path, b"not a png")
    assert not attach_thumbnail(tmp_path / "missing.shcad", PNG)
    assert read_thumbnail(tmp_path / "missing.shcad") is None
    (tmp_path / "junk.shcad").write_bytes(b"nope")
    assert read_thumbnail(tmp_path / "junk.shcad") is None and not attach_thumbnail(tmp_path / "junk.shcad", PNG)
    assert not list(tmp_path.glob("*.tmp"))


# -- autosave / recovery ----------------------------------------------------------------------------------


def _write_part(path):
    document = Document(name="doc")
    Session(document).execute("part_create", {"name": "Z"})
    save_document(document, path)


def test_recovery_flow_crash_vs_clean_close(tmp_path):
    store = RecoveryStore(tmp_path / "rec", pid=111, alive=lambda pid: pid == 222)
    mine = store.new_id()
    entry = store.write(mine, "part", "未命名", None, _write_part)
    assert entry.exists and store.entries()[0].id == mine
    assert store.recoverable() == []  # own process: not a crash
    store.write(mine, "part", "未命名", "C:/x/a.shcad", _write_part)  # a second autosave replaces the first
    assert len(store.entries()) == 1 and store.entries()[0].original_path == "C:/x/a.shcad"
    store.discard(mine)
    assert store.entries() == [] and not list((tmp_path / "rec").glob("*"))
    # a crashed process leaves its copy behind; one that still runs does not count
    crashed = RecoveryStore(tmp_path / "rec", pid=333, alive=lambda pid: False)
    crashed.write("c1", "part", "壞掉的", "C:/y/b.shcad", _write_part)
    other = RecoveryStore(tmp_path / "rec", pid=222)
    other.write("o1", "assembly", "別人", None, lambda p: p.write_bytes(b"x"))
    found = store.recoverable()
    assert [e.id for e in found] == ["c1"] and found[0].title == "b.shcad" and found[0].kind == "part"
    assert load_document(found[0].file).parts[0].name == "Z"
    store.discard("c1")
    assert [e.id for e in store.entries()] == ["o1"]


def test_old_copies_are_dropped_and_half_written_ones_ignored(tmp_path):
    store = RecoveryStore(tmp_path / "rec", pid=1, alive=lambda pid: False)
    RecoveryStore(tmp_path / "rec", pid=9).write("old", "part", "n", None, _write_part)
    meta = tmp_path / "rec" / "old.json"
    data = json.loads(meta.read_text(encoding="utf-8"))
    data["saved_at"] = time.time() - 40 * 86400
    meta.write_text(json.dumps(data), encoding="utf-8")
    (tmp_path / "rec" / "half.shcad").write_bytes(b"data without metadata")
    (tmp_path / "rec" / "bad.json").write_text("{", encoding="utf-8")
    assert store.recoverable() == []
    assert not (tmp_path / "rec" / "old.shcad").exists()  # the old copy was deleted
    os.utime(tmp_path / "rec" / "half.shcad", (1, 1))
    assert store.sweep_orphans() >= 1 and not (tmp_path / "rec" / "half.shcad").exists()


def test_failing_writer_leaves_no_entry(tmp_path):
    store = RecoveryStore(tmp_path / "rec", pid=1)

    def boom(path):
        raise OSError("disk full")

    with pytest.raises(OSError):
        store.write("x", "part", "n", None, boom)
    assert store.entries() == []


def test_pid_alive_never_kills_and_knows_itself():
    assert pid_alive(os.getpid())
    assert not pid_alive(0) and not pid_alive(-5)
    assert not pid_alive(4_000_000)
