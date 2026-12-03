"""Wave Z: an assembly component uses a configuration (組態) of its part file; the BOM lists configurations apart."""

from __future__ import annotations

from pathlib import Path

import pytest

from assembly_helpers import make_part_file
from shincad.assembly.bom import build_bom, bom_csv
from shincad.assembly.fileio import load_assembly, save_assembly
from shincad.assembly.library import library
from shincad.assembly.model import get_assembly
from shincad.assembly.problem import component_shapes
from shincad.core.fileio import load_document, save_document
from shincad.core.session import Session
from wave_v_helpers import insert, new_session


def make_post(path: Path) -> Path:
    """A Ø8 post, 20 mm tall (預設), with the configurations 長 (40 mm, 說明 長柱) and 短 (10 mm)."""
    make_part_file(path, cylinders=[(0, 0, 4, 20)], name="post")
    document = load_document(path)
    session = Session(document)
    part = document.parts[0]
    extrude = next(f.id for f in part.features if f.type == "extrude")
    for name, height, description in (("長", 40, "長柱"), ("短", 10, "")):
        assert session.execute("config_add", {"part_id": part.id, "name": name, "description": description}).ok
        result = session.execute(
            "config_set_value", {"part_id": part.id, "config": name, "kind": "feature_param", "feature_id": extrude, "key": "depth", "value": height}
        )
        assert result.ok, result.message
    save_document(document, path)
    return path


def height_of(shape) -> float:
    box = shape.BoundingBox()
    return box.zmax - box.zmin


def test_the_library_loads_the_configured_shape_and_lists_the_configurations(tmp_path):
    post = make_post(tmp_path / "post.shcad")
    assert library.configurations(post) == ("預設", "長", "短")
    assert height_of(library.load(post)[0]) == pytest.approx(20)
    assert height_of(library.load(post, "長")[0]) == pytest.approx(40)
    assert height_of(library.load(post, "短")[0]) == pytest.approx(10)
    shape, error = library.load(post, "不存在")
    assert shape is None and "不存在" in error
    assert library.properties(post, "長") == {"description": "長柱"}
    assert library.configurations(tmp_path / "nothing.shcad") == ()


def test_a_component_can_use_a_configuration(tmp_path):
    post = make_post(tmp_path / "post.shcad")
    document, session = new_session()
    a = insert(session, post, fixed=True)
    b = insert(session, post, [50, 0, 0])
    assert get_assembly(document).component(b).config == ""
    result = session.execute("component_config_set", {"component_id": b, "config": "長"})
    assert result.ok, result.message
    shapes, errors = component_shapes(get_assembly(document))
    assert not errors
    assert height_of(shapes[a]) == pytest.approx(20) and height_of(shapes[b]) == pytest.approx(40)
    listing = session.execute("component_config_list", {"component_id": b}).data
    assert listing == {"component_id": b, "config": "長", "available": ["預設", "長", "短"]}
    assert not session.execute("component_config_set", {"component_id": b, "config": "沒有這個"}).ok
    # back to the saved configuration
    assert session.execute("component_config_set", {"component_id": b, "config": ""}).ok
    shapes, _ = component_shapes(get_assembly(document))
    assert height_of(shapes[b]) == pytest.approx(20)


def test_the_component_configuration_is_saved_and_reopened(tmp_path):
    post = make_post(tmp_path / "post.shcad")
    document, session = new_session()
    insert(session, post, fixed=True)
    b = insert(session, post, [50, 0, 0])
    assert session.execute("component_config_set", {"component_id": b, "config": "短"}).ok
    target = tmp_path / "pair.shasm"
    save_assembly(document, target)
    reopened = load_assembly(target)
    assembly = get_assembly(reopened)
    assert [c.config for c in assembly.components] == ["", "短"]
    shapes, _ = component_shapes(assembly)
    assert height_of(shapes[assembly.components[1].id]) == pytest.approx(10)


def test_the_bom_lists_different_configurations_as_different_items(tmp_path):
    post = make_post(tmp_path / "post.shcad")
    document, session = new_session()
    insert(session, post, fixed=True)
    insert(session, post, [50, 0, 0])
    third = insert(session, post, [100, 0, 0])
    fourth = insert(session, post, [150, 0, 0])
    for component in (third, fourth):
        assert session.execute("component_config_set", {"component_id": component, "config": "長"}).ok
    rows = build_bom(get_assembly(document))
    assert [(r.name, r.qty, r.description) for r in rows] == [("post", 2, ""), ("post〔長〕", 2, "長柱")]
    assert "post〔長〕" in bom_csv(rows)
    assert [r.qty for r in build_bom(get_assembly(document), "parts")] == [2, 2]
    assert session.execute("bom_info", {}).ok


def test_a_subassembly_keeps_the_configurations_of_its_components(tmp_path):
    post = make_post(tmp_path / "post.shcad")
    inner, inner_session = new_session()
    insert(inner_session, post, fixed=True)
    second = insert(inner_session, post, [50, 0, 0])
    assert inner_session.execute("component_config_set", {"component_id": second, "config": "長"}).ok
    sub = tmp_path / "sub.shasm"
    save_assembly(inner, sub)
    document, session = new_session()
    insert(session, sub, fixed=True)
    assert height_of(library.load(sub)[0]) == pytest.approx(40)
    rows = build_bom(get_assembly(document), "parts")
    assert sorted((r.name, r.qty) for r in rows) == [("post", 1), ("post〔長〕", 1)]
