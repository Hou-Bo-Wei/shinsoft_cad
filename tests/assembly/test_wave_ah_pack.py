"""Wave AH: 打包 (Pack and Go) of assemblies and drawings, and the productivity commands."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from assembly_helpers import make_part_file
from shincad.assembly.fileio import load_assembly, save_assembly
from shincad.core.commands import default_registry
from shincad.core.document import Document
from shincad.core.options import reset_app_options
from shincad.core.packandgo import PackError, collect_references, pack_and_go
from shincad.core.session import Session
from shincad.core.thumbnail import attach_thumbnail, read_thumbnail
from shincad.drawing.fileio import load_drawing, new_drawing_document, save_drawing
from wave_v_helpers import insert, new_session

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 20


def _nested(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    """parts/a.shcad, parts/b.shcad, sub/duo.shasm (a + b), top.shasm (duo + a), top.shdrw."""
    parts = tmp_path / "src" / "parts"
    parts.mkdir(parents=True)
    a = make_part_file(parts / "a.shcad", box=(0, 0, 20, 10), name="A")
    b = make_part_file(parts / "b.shcad", box=(0, 0, 10, 10), name="B")
    document, session = new_session()
    insert(session, a, fixed=True)
    insert(session, b, [30, 0, 0], fixed=True)
    (tmp_path / "src" / "sub").mkdir()
    duo = tmp_path / "src" / "sub" / "duo.shasm"
    save_assembly(document, duo)
    top_doc, top_session = new_session()
    insert(top_session, duo, fixed=True)
    insert(top_session, a, [0, 50, 0], fixed=True)
    top = tmp_path / "src" / "top.shasm"
    save_assembly(top_doc, top)
    return a, b, duo, top


def test_collect_references_follows_subassemblies_once(tmp_path):
    a, b, duo, top = _nested(tmp_path)
    files, missing = collect_references(top)
    assert [f.name for f in files] == ["top.shasm", "duo.shasm", "a.shcad", "b.shcad"] and missing == []
    assert collect_references(a)[0] == [a.resolve()]


def test_pack_assembly_into_a_folder_and_open_it_elsewhere(tmp_path):
    a, b, duo, top = _nested(tmp_path)
    attach_thumbnail(top, PNG)
    result = pack_and_go(top, tmp_path / "out")
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["a.shcad", "b.shcad", "duo.shasm", "top.shasm"]
    assert result.missing == [] and result.main == tmp_path / "out" / "top.shasm"
    assert read_thumbnail(tmp_path / "out" / "top.shasm") == PNG  # the preview travels along
    # make the originals disappear: the pack must stand on its own, also after being moved
    moved = tmp_path / "moved"
    (tmp_path / "out").rename(moved)
    for original in (a, b, duo, top):
        original.unlink()
    document = load_assembly(moved / "top.shasm")
    paths = {Path(c["part_path"]) for c in document.assembly_data["components"]}
    assert paths == {moved / "duo.shasm", moved / "a.shcad"}
    status = document.runtime.get("assembly_status")
    assert status is None or not getattr(status, "errors", None)


def test_pack_zip_and_flat_name_collisions(tmp_path):
    a, b, duo, top = _nested(tmp_path)
    other = tmp_path / "src" / "other"
    other.mkdir()
    twin = make_part_file(other / "a.shcad", box=(0, 0, 5, 5), name="Twin")  # a second "a.shcad"
    document, session = new_session()
    insert(session, a, fixed=True)
    insert(session, twin, [40, 0, 0], fixed=True)
    both = tmp_path / "src" / "both.shasm"
    save_assembly(document, both)
    result = pack_and_go(both, tmp_path / "pack.zip", as_zip=True)
    assert result.zip_path == tmp_path / "pack.zip"
    with zipfile.ZipFile(tmp_path / "pack.zip") as archive:
        assert sorted(archive.namelist()) == ["a.shcad", "a_2.shcad", "both.shasm"]
        archive.extractall(tmp_path / "unzipped")
    loaded = load_assembly(tmp_path / "unzipped" / "both.shasm")
    assert {Path(c["part_path"]).name for c in loaded.assembly_data["components"]} == {"a.shcad", "a_2.shcad"}
    assert all(Path(c["part_path"]).parent == tmp_path / "unzipped" for c in loaded.assembly_data["components"])


def test_pack_drawing_with_its_model_and_missing_reference(tmp_path):
    a, b, duo, top = _nested(tmp_path)
    drawing = new_drawing_document(str(top))
    drawing_path = tmp_path / "src" / "top.shdrw"
    save_drawing(drawing, drawing_path)
    result = pack_and_go(drawing_path, tmp_path / "dpack")
    assert sorted(p.name for p in (tmp_path / "dpack").iterdir()) == ["a.shcad", "b.shcad", "duo.shasm", "top.shasm", "top.shdrw"]
    assert Path(load_drawing(tmp_path / "dpack" / "top.shdrw").drawing_data["model"]["path"]) == tmp_path / "dpack" / "top.shasm"
    b.unlink()
    files, missing = collect_references(duo)
    assert [f.name for f in files] == ["duo.shasm", "a.shcad"] and len(missing) == 1 and "b" in missing[0].lower()
    result = pack_and_go(duo, tmp_path / "partial")
    assert len(result.missing) == 1 and (tmp_path / "partial" / "duo.shasm").is_file()


def test_pack_refuses_overwriting_and_unknown_sources(tmp_path):
    a, b, duo, top = _nested(tmp_path)
    pack_and_go(duo, tmp_path / "out")
    with pytest.raises(PackError, match="同名"):
        pack_and_go(duo, tmp_path / "out")
    with pytest.raises(PackError):
        pack_and_go(tmp_path / "missing.shasm", tmp_path / "x")
    (tmp_path / "plain.txt").write_text("x")
    with pytest.raises(PackError):
        pack_and_go(tmp_path / "plain.txt", tmp_path / "y")


def test_pack_and_go_command_is_a_file_command(tmp_path, monkeypatch):
    a, b, duo, top = _nested(tmp_path)
    registry = default_registry()
    assert registry.get("pack_and_go").touches_files
    assert "pack_and_go" not in {t["function"]["name"] for t in registry.tool_schemas()}
    session = Session(Document())
    result = session.execute("pack_and_go", {"source": str(duo), "destination": str(tmp_path / "cmd_out")})
    assert result.ok, result.message
    assert sorted(result.data["files"]) == ["a.shcad", "b.shcad", "duo.shasm"] and result.data["missing"] == []
    assert not session.execute("pack_and_go", {"source": str(tmp_path / "nope.shasm"), "destination": str(tmp_path / "z")}).ok


def test_options_commands_are_visible_to_the_assistant_and_validated(tmp_path, monkeypatch):
    monkeypatch.setenv("SHINCAD_DATA_DIR", str(tmp_path / "data"))
    reset_app_options()
    names = {t["function"]["name"] for t in default_registry().tool_schemas()}
    assert {"document_properties_get", "document_properties_set", "options_get", "options_set"} <= names
    session = Session(Document())
    result = session.execute("options_set", {"autosave_minutes": 2, "background_top": "#abcdef"})
    assert result.ok and result.data["autosave_minutes"] == 2 and result.data["background_top"] == "#ABCDEF"
    assert session.execute("options_get", {}).data["autosave_minutes"] == 2
    assert not session.execute("options_set", {"autosave_minutes": 0}).ok
    assert not session.execute("options_set", {"hover_color": "orange"}).ok
    assert (tmp_path / "data" / "options.json").is_file()
    reset_app_options()
