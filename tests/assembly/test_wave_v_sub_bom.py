"""Wave V: subassemblies (.shasm as a component) and the assembly BOM."""

from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pytest

from assembly_helpers import find_face, make_part_file, shape_of
from shincad.assembly.bom import BOM_HEADERS, build_bom, bom_csv, write_bom_csv
from shincad.assembly.fileio import load_assembly, save_assembly
from shincad.assembly.library import library
from shincad.assembly.model import get_assembly
from shincad.assembly.problem import get_status
from wave_v_helpers import add_mate, face, insert, new_session, pose_of, position_of


def make_pair_assembly(folder: Path, name: str = "pair") -> tuple[Path, Path]:
    """A subassembly of two blocks 10 mm apart (distance mate) saved as ``<name>.shasm``; returns (file, block part)."""
    block = make_part_file(folder / "block.shcad", box=(0, 0, 20, 20), thickness=10, name="方塊")
    document, session = new_session()
    a = insert(session, block, fixed=True, name="左塊")
    b = insert(session, block, [30, 0, 0], name="右塊")
    shape = shape_of(block)
    add_mate(session, {"type": "distance", "value": 10, "refs": [
        face(a, find_face(shape, "plane", normal=(1, 0, 0))), face(b, find_face(shape, "plane", normal=(-1, 0, 0)))]})
    target = folder / f"{name}.shasm"
    save_assembly(document, target)
    return target, block


def test_subassembly_is_inserted_as_one_rigid_component(tmp_path):
    pair, _block = make_pair_assembly(tmp_path)
    document, session = new_session()
    first = insert(session, pair, fixed=True)
    second = insert(session, pair, [0, 100, 0])
    assembly = get_assembly(document)
    assert [c.name for c in assembly.components] == ["pair-1", "pair-2"]
    shape = shape_of(pair)
    box = shape.BoundingBox()
    assert (box.xmin, box.xmax) == pytest.approx((0.0, 50.0))  # two 20 mm blocks with a 10 mm gap
    assert len(shape.Solids()) == 2
    assert position_of(document, second)[1] == pytest.approx(100.0)
    assert get_status(document).solved
    assert first != second


def test_subassembly_children_form_a_tree(tmp_path):
    pair, _ = make_pair_assembly(tmp_path)
    nodes = library.children(pair)
    assert [n.name for n in nodes] == ["左塊", "右塊"]
    assert all(n.kind == "part" for n in nodes)
    assert library.children(tmp_path / "block.shcad") == ()


def test_mate_to_geometry_inside_a_subassembly(tmp_path):
    pair, block = make_pair_assembly(tmp_path)
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 200, 100), thickness=5, name="底板")
    document, session = new_session()
    base = insert(session, plate, fixed=True)
    sub = insert(session, pair, [20, 20, 40])
    sub_shape, plate_shape = shape_of(pair), shape_of(plate)
    # the top face of the *right* block, which exists only inside the subassembly's compound
    inner_top = find_face(sub_shape, "plane", normal=(0, 0, 1), near=(40, 10, 10))
    plate_top = find_face(plate_shape, "plane", normal=(0, 0, 1))
    add_mate(session, {"type": "coincident", "refs": [face(base, plate_top), face(sub, inner_top)]})
    assert position_of(document, sub)[2] == pytest.approx(5.0 - 10.0, abs=1e-6)  # block top (z = 10) meets plate top (z = 5)
    geometry = session.execute("component_geometry", {"component_id": sub})
    assert geometry.ok and len(geometry.data["faces"]) == 12  # both blocks' faces are selectable


def test_a_subassembly_can_be_inserted_twice_and_each_copy_is_mated_alone(tmp_path):
    pair, _ = make_pair_assembly(tmp_path)
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 200, 100), thickness=5, name="底板")
    document, session = new_session()
    base = insert(session, plate, fixed=True)
    left = insert(session, pair, [10, 10, 0])
    right = insert(session, pair, [10, 60, 0])
    sub_shape, plate_shape = shape_of(pair), shape_of(plate)
    bottom = find_face(sub_shape, "plane", normal=(0, 0, -1), near=(10, 10, 0))
    top = find_face(plate_shape, "plane", normal=(0, 0, 1))
    for comp in (left, right):
        add_mate(session, {"type": "coincident", "refs": [face(base, top), face(comp, bottom)]})
    assert position_of(document, left)[2] == pytest.approx(5.0)
    assert position_of(document, right)[2] == pytest.approx(5.0)
    assert get_status(document).solved


def test_saved_assembly_reopens_after_the_folder_moved(tmp_path):
    source = tmp_path / "src"
    source.mkdir()
    pair, _ = make_pair_assembly(source)
    document, session = new_session()
    insert(session, pair, fixed=True)
    insert(session, pair, [0, 80, 0])
    top = source / "top.shasm"
    save_assembly(document, top)
    assert get_assembly(load_assembly(top)).components[0].rel_path == "pair.shasm"
    moved = tmp_path / "elsewhere"
    shutil.copytree(source, moved)
    shutil.rmtree(source)
    reopened = load_assembly(moved / "top.shasm")
    assembly = get_assembly(reopened)
    assert all(Path(c.part_path).parent == moved.resolve() for c in assembly.components)
    assert get_status(reopened).solved
    assert shape_of(moved / "pair.shasm") is not None  # the parts inside the subassembly were found relative to it too


def test_nested_subassemblies(tmp_path):
    pair, block = make_pair_assembly(tmp_path)
    document, session = new_session()
    insert(session, pair, fixed=True)
    insert(session, pair, [0, 60, 0])
    insert(session, block, [0, 120, 0])
    outer = tmp_path / "outer.shasm"
    save_assembly(document, outer)
    top_document, top_session = new_session()
    insert(top_session, outer, fixed=True)
    shape = shape_of(outer)
    assert len(shape.Solids()) == 5
    nodes = library.children(outer)
    assert [n.kind for n in nodes] == ["assembly", "assembly", "part"]
    assert [n.name for n in nodes[0].children] == ["左塊", "右塊"]


def test_a_subassembly_that_contains_itself_is_reported(tmp_path):
    block = make_part_file(tmp_path / "block.shcad", box=(0, 0, 20, 20), thickness=10, name="方塊")
    document, session = new_session()
    insert(session, block, fixed=True)
    loop = tmp_path / "loop.shasm"
    save_assembly(document, loop)
    # now make the file contain itself
    again = load_assembly(loop)
    data = again.assembly_data
    data["components"].append({**data["components"][0], "id": "self", "name": "自己", "part_path": str(loop.resolve()),
                               "rel_path": "loop.shasm", "fixed": False})
    again.assembly_data = data
    save_assembly(again, loop)
    shape, error = library.load(loop)
    assert shape is None and "循環" in error
    parent, parent_session = new_session()
    result = parent_session.execute("component_insert", {"path": str(loop)})
    assert not result.ok and "循環" in result.message


def test_a_changed_part_inside_a_subassembly_makes_the_subassembly_stale(tmp_path):
    pair, block = make_pair_assembly(tmp_path)
    shape_of(pair)
    assert not library.is_stale(pair)
    make_part_file(block, box=(0, 0, 25, 25), thickness=12, name="方塊")
    assert library.is_stale(pair)
    box = shape_of(pair).BoundingBox()
    assert box.zmax == pytest.approx(12.0)
    assert not library.is_stale(pair)


def test_component_insert_accepts_assemblies_and_rejects_other_files(tmp_path):
    pair, _ = make_pair_assembly(tmp_path)
    document, session = new_session()
    assert session.execute("component_insert", {"path": str(pair)}).ok
    other = tmp_path / "x.step"
    other.write_text("x")
    result = session.execute("component_insert", {"path": str(other)})
    assert not result.ok and ".shasm" in result.message


# ---------------------------------------------------------------------------
# BOM


def bom_assembly(tmp_path):
    pair, block = make_pair_assembly(tmp_path)
    bolt = make_part_file(tmp_path / "bolt.shcad", cylinders=[(0, 0, 3, 12)], name="螺栓")
    document, session = new_session()
    insert(session, pair, fixed=True)
    insert(session, pair, [0, 60, 0])
    for i in range(3):
        insert(session, bolt, [100 + 20 * i, 0, 0])
    insert(session, block, [0, 200, 0])
    return document, session, pair, block, bolt


def test_bom_top_level_groups_identical_files_and_counts_subassemblies_once(tmp_path):
    document, _session, pair, block, bolt = bom_assembly(tmp_path)
    rows = build_bom(get_assembly(document), "top")
    assert [(r.item, r.name, r.qty) for r in rows] == [("1", "pair", 2), ("2", "bolt", 3), ("3", "block", 1)]
    assert rows[0].is_assembly and not rows[1].is_assembly
    assert rows[1].file == "bolt.shcad"


def test_bom_indented_numbers_the_parts_inside_a_subassembly(tmp_path):
    document, *_ = bom_assembly(tmp_path)
    rows = build_bom(get_assembly(document), "indented")
    assert [(r.item, r.qty, r.level) for r in rows] == [
        ("1", 2, 0), ("1.1", 2, 1), ("2", 3, 0), ("3", 1, 0)]
    assert rows[1].name == "block"  # both blocks are the same file: one row, quantity 2 per subassembly


def test_bom_parts_only_multiplies_through_the_subassemblies(tmp_path):
    document, *_ = bom_assembly(tmp_path)
    rows = build_bom(get_assembly(document), "parts")
    quantities = {r.name: r.qty for r in rows}
    assert quantities == {"block": 5, "bolt": 3}  # 2 subassemblies x 2 blocks + 1 loose block
    assert all(not r.is_assembly for r in rows)


def test_bom_leaves_out_suppressed_components_and_rejects_unknown_modes(tmp_path):
    document, session, *_ = bom_assembly(tmp_path)
    bolt_ids = [c.id for c in get_assembly(document).components if c.name.startswith("bolt")]
    session.execute("component_suppress", {"component_id": bolt_ids[0], "suppressed": True})
    rows = build_bom(get_assembly(document), "top")
    assert {r.name: r.qty for r in rows}["bolt"] == 2
    with pytest.raises(ValueError):
        build_bom(get_assembly(document), "unknown")


def test_bom_csv_has_chinese_headers_and_opens_in_excel(tmp_path):
    document, *_ = bom_assembly(tmp_path)
    rows = build_bom(get_assembly(document), "indented")
    text = bom_csv(rows)
    assert text.splitlines()[0] == ",".join(BOM_HEADERS)
    assert "項次,零件名稱,數量,說明,材質,檔案" in text
    target = write_bom_csv(rows, tmp_path / "bom.csv")
    raw = target.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")  # UTF-8 with BOM, Excel reads the Chinese headers
    assert "1.1" in raw.decode("utf-8-sig")


def test_bom_commands(tmp_path):
    document, session, *_ = bom_assembly(tmp_path)
    info = session.execute("bom_info", {"mode": "parts"})
    assert info.ok and info.data["count"] == 2
    assert info.data["rows"][0]["qty"] == 5
    export = session.execute("bom_export", {"path": str(tmp_path / "out"), "mode": "indented"})
    assert export.ok, export.message
    assert Path(export.data["path"]).suffix == ".csv" and Path(export.data["path"]).exists()
    bad = session.execute("bom_info", {"mode": "nonsense"})
    assert not bad.ok


def test_bom_shows_material_and_description_when_the_part_has_them(tmp_path):
    from shincad.core.document import Part
    from shincad.core.fileio import load_document, save_document

    if not hasattr(Part("p", "p"), "material"):
        pytest.skip("parts carry no material yet")
    bolt = make_part_file(tmp_path / "bolt.shcad", cylinders=[(0, 0, 3, 12)], name="螺栓")
    part_doc = load_document(bolt)
    part_doc.parts[0].material = {"name": "不鏽鋼 304"}
    save_document(part_doc, bolt)
    library.invalidate()
    document, session = new_session()
    insert(session, bolt, fixed=True)
    row = build_bom(get_assembly(document))[0]
    assert row.material == "不鏽鋼 304"
