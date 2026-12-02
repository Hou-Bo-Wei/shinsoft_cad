"""Wave X: material library, part material / colour commands and mass properties with a material."""

from __future__ import annotations

import json

import pytest

from shincad.core.document import Document
from shincad.core.fileio import load_document, save_document
from shincad.core.materials import Material, MaterialError, MaterialLibrary, builtin_materials, library_path
from shincad.core.session import Session
from shincad.kernel.measure import mass_properties
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane


@pytest.fixture(autouse=True)
def _library_file(tmp_path, monkeypatch):
    monkeypatch.setenv("SHINCAD_MATERIALS", str(tmp_path / "materials.json"))
    return tmp_path / "materials.json"


def _part_with_block(x=40.0, y=30.0, z=10.0):
    session = Session()
    part_id = session.execute("part_create", {"name": "p"}).data["part_id"]
    sk = Sketch(SketchPlane.named("top"))
    sk.add_rectangle(0, 0, x, y)
    sid = session.execute("feature_add", {"part_id": part_id, "type": "sketch", "params": {"sketch": sk.to_dict()}}).data["feature_id"]
    result = session.execute("feature_add", {"part_id": part_id, "type": "extrude", "params": {"sketch": sid, "depth": z}})
    assert result.data["state"] == "ok"
    return session, session.document.parts[0], part_id


# -- library --------------------------------------------------------------------------------------


def test_the_library_starts_with_the_common_materials_and_is_written_to_the_user_file(_library_file):
    assert library_path() == _library_file and not _library_file.exists()
    library = MaterialLibrary.load()
    for name in ("鋁合金 6061", "鋼 AISI 1020", "不鏽鋼 304", "ABS", "黃銅", "銅"):
        assert library.get(name) is not None, name
    assert _library_file.exists()
    data = json.loads(_library_file.read_text(encoding="utf-8"))
    assert {m["name"] for m in data["materials"]} == {m.name for m in builtin_materials()}
    aluminium = library.get("鋁合金 6061")
    assert aluminium.density == 2700 and aluminium.elastic_modulus == pytest.approx(68.9) and aluminium.poisson_ratio == pytest.approx(0.33)


def test_the_library_keeps_the_users_edits_and_never_re_adds_deleted_entries(_library_file):
    library = MaterialLibrary.load()
    library.remove("銅")
    library.add(Material("PLA", 1240, 3.5, 0.36, "#e0c040", "塑膠"))
    library.save()
    again = MaterialLibrary.load()
    assert again.get("銅") is None and again.get("pla").density == 1240
    again.update("PLA", Material("PLA+", 1250, 3.6, 0.36, "#e0c040", "塑膠"))
    assert again.get("PLA") is None and again.get("PLA+") is not None
    with pytest.raises(MaterialError):
        again.add(Material("abs", 1000))  # same name, any case


def test_a_damaged_library_file_is_not_overwritten(_library_file):
    _library_file.write_text("{ not json", encoding="utf-8")
    library = MaterialLibrary.load()
    assert library.get("ABS") is not None
    assert _library_file.read_text(encoding="utf-8") == "{ not json"


@pytest.mark.parametrize(
    "kwargs",
    [{"density": 0}, {"density": -5}, {"density": float("nan")}, {"density": 1000, "poisson_ratio": 0.5},
     {"density": 1000, "color": "red"}, {"density": 1000, "elastic_modulus": -1}],
)
def test_invalid_materials_are_rejected(kwargs):
    with pytest.raises(MaterialError):
        Material("x", **kwargs)
    with pytest.raises(MaterialError):
        Material("  ", 1000)


def test_material_units_and_colour():
    material = Material("x", 7850, color="#FF8000")
    assert material.density_g_mm3 == pytest.approx(7.85e-3)
    assert material.color == "#ff8000" and material.rgb == pytest.approx((1.0, 128 / 255, 0.0))


# -- commands and the document ------------------------------------------------------------------------


def test_part_material_set_by_name_stores_a_snapshot_and_is_undoable():
    session, part, part_id = _part_with_block()
    assert part.material is None
    result = session.execute("part_material_set", {"part_id": part_id, "name": "鋁合金 6061"})
    assert result.ok, result.message
    assert part.material["name"] == "鋁合金 6061" and part.material["density"] == 2700
    session.undo()
    assert part.material is None if session.document.parts[0] is part else session.document.parts[0].material is None


def test_part_material_set_custom_clear_and_errors():
    session, part, part_id = _part_with_block()
    assert session.execute("part_material_set", {"part_id": part_id, "name": "我的合金", "density": 4500, "color": "#123456"}).ok
    assert session.document.parts[0].material["density"] == 4500
    assert session.execute("part_material_set", {"part_id": part_id, "name": ""}).ok
    assert session.document.parts[0].material is None
    assert not session.execute("part_material_set", {"part_id": part_id, "name": "不存在的材質"}).ok
    assert not session.execute("part_material_set", {"part_id": part_id, "name": "x", "density": -1}).ok
    assert not session.execute("part_material_set", {"part_id": "nope", "name": "ABS"}).ok


def test_part_color_override_set_and_cleared():
    session, part, part_id = _part_with_block()
    assert session.execute("part_color_set", {"part_id": part_id, "color": "#ABCDEF"}).ok
    assert session.document.parts[0].color_override == "#abcdef"
    assert not session.execute("part_color_set", {"part_id": part_id, "color": "blue"}).ok
    assert session.execute("part_color_set", {"part_id": part_id, "color": None}).ok
    assert session.document.parts[0].color_override is None


def test_material_and_colour_override_are_saved_in_the_project_file(tmp_path):
    session, part, part_id = _part_with_block()
    session.execute("part_material_set", {"part_id": part_id, "name": "黃銅"})
    session.execute("part_color_set", {"part_id": part_id, "color": "#102030"})
    path = tmp_path / "m.shcad"
    save_document(session.document, path)
    loaded = load_document(path)
    assert loaded.parts[0].material["name"] == "黃銅" and loaded.parts[0].color_override == "#102030"
    # a part without them writes neither key (older readers stay happy)
    plain = Document("x")
    plain.add_part("a")
    assert "material" not in plain.to_dict()["parts"][0] and "color_override" not in plain.to_dict()["parts"][0]


def test_the_material_commands_are_offered_to_the_assistant():
    from shincad.core.commands import default_registry

    names = default_registry().names()
    assert "part_material_set" in names and "part_color_set" in names
    schemas = {s["function"]["name"]: s for s in default_registry().tool_schemas()}
    assert "part_material_set" in schemas


# -- mass with a material ------------------------------------------------------------------------------


def test_mass_follows_the_density():
    session, part, part_id = _part_with_block(40, 30, 10)
    session.execute("part_material_set", {"part_id": part_id, "name": "鋼 AISI 1020"})
    material = Material.from_dict(session.document.parts[0].material)
    props = mass_properties(session.document.parts[0].shape, material.density)
    assert props.mass == pytest.approx(40 * 30 * 10 * 7870e-6)  # g
    assert props.volume == pytest.approx(12000.0)
