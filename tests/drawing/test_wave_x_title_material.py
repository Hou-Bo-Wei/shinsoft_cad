"""Wave X: a new drawing of a part takes the part's material name into the title block."""

from __future__ import annotations

from shincad.core.document import Document
from shincad.core.fileio import save_document
from shincad.drawing.fileio import new_drawing_document


def _saved_part(tmp_path, material):
    doc = Document("p")
    part = doc.add_part("零件1")
    part.material = material
    path = tmp_path / "p.shcad"
    save_document(doc, path)
    return str(path)


def test_the_title_block_material_comes_from_the_part(tmp_path):
    path = _saved_part(tmp_path, {"name": "鋁合金 6061", "density": 2700.0})
    assert new_drawing_document(path).drawing_data["title"]["material"] == "鋁合金 6061"


def test_no_material_or_no_model_leaves_the_field_empty(tmp_path):
    assert new_drawing_document(_saved_part(tmp_path, None)).drawing_data["title"]["material"] == ""
    assert new_drawing_document().drawing_data["title"]["material"] == ""
    assert new_drawing_document(str(tmp_path / "missing.shcad")).drawing_data["title"]["material"] == ""
