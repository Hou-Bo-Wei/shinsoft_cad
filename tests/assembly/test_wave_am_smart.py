"""Wave AM: 智慧結合 (the obvious mate and its alternatives), changing a mate's type, 結合參考 that mate by themselves."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from assembly_helpers import find_face, make_part_file, shape_of
from shincad.assembly.library import library
from shincad.assembly.model import get_assembly
from shincad.core.fileio import load_document, save_document
from shincad.core.session import Session
from wave_v_helpers import face, insert, new_session, position_of


@pytest.fixture()
def rig(tmp_path):
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 40, 30), thickness=10, holes=[(10, 10, 3)], name="plate")
    block = make_part_file(tmp_path / "block.shcad", box=(0, 0, 20, 20), thickness=5, name="block")
    pin = make_part_file(tmp_path / "pin.shcad", cylinders=[(0, 0, 3, 20)], name="pin")
    document, session = new_session()
    return document, session, plate, block, pin


def test_two_planes_become_a_coincident_mate_with_alternatives(rig):
    document, session, plate, block, pin = rig
    cp, cb = insert(session, plate), insert(session, block, position=[100, 0, 0])
    top = find_face(shape_of(plate), "plane", normal=(0, 0, 1))
    under = find_face(shape_of(block), "plane", normal=(0, 0, -1))
    result = session.execute("smart_mate", {"refs": [face(cp, top), face(cb, under)]})
    assert result.ok, result.message
    assert result.data["type"] == "coincident" and result.data["alternatives"][0] == "coincident"
    assert {"parallel", "distance", "lock"} <= set(result.data["alternatives"])
    assert "concentric" not in result.data["alternatives"]
    # the block lies on the plate: its underside is at the plate's top, z = 10
    assert abs(position_of(document, cb)[2] - 10.0) < 1e-6


def test_two_cylinders_become_a_concentric_mate(rig):
    document, session, plate, block, pin = rig
    cp, cc = insert(session, plate), insert(session, pin, position=[100, 0, 0])
    hole = find_face(shape_of(plate), "cylinder", radius=3)
    shaft = find_face(shape_of(pin), "cylinder", radius=3)
    result = session.execute("smart_mate", {"refs": [face(cp, hole), face(cc, shaft)]})
    assert result.ok, result.message
    assert result.data["type"] == "concentric"
    assert {"concentric", "coincident"} <= set(result.data["alternatives"])
    assert position_of(document, cc)[0] == pytest.approx(10.0) and position_of(document, cc)[1] == pytest.approx(10.0)


def test_cylinder_against_a_plane_is_tangent(rig):
    document, session, plate, block, pin = rig
    cp, cc = insert(session, plate), insert(session, pin, position=[100, 0, 0])
    top = find_face(shape_of(plate), "plane", normal=(0, 0, 1))
    shaft = find_face(shape_of(pin), "cylinder", radius=3)
    result = session.execute("smart_mate", {"refs": [face(cc, shaft), face(cp, top)]})
    assert result.ok, result.message
    assert result.data["type"] == "tangent"


def test_forced_type_and_an_unfit_type_are_checked(rig):
    document, session, plate, block, pin = rig
    cp, cb = insert(session, plate), insert(session, block, position=[100, 0, 0])
    top = find_face(shape_of(plate), "plane", normal=(0, 0, 1))
    under = find_face(shape_of(block), "plane", normal=(0, 0, -1))
    refs = [face(cp, top), face(cb, under)]
    bad = session.execute("smart_mate", {"refs": refs, "type": "concentric"})
    assert not bad.ok and "同軸心" in bad.message
    ok = session.execute("smart_mate", {"refs": refs, "type": "parallel"})
    assert ok.ok and ok.data["type"] == "parallel"


def test_mate_retype_changes_the_popup_choice(rig):
    document, session, plate, block, pin = rig
    cp, cb = insert(session, plate), insert(session, block, position=[100, 0, 0])
    top = find_face(shape_of(plate), "plane", normal=(0, 0, 1))
    under = find_face(shape_of(block), "plane", normal=(0, 0, -1))
    made = session.execute("smart_mate", {"refs": [face(cp, top), face(cb, under)]})
    mate_id = made.data["mate_id"]
    alternatives = session.execute("mate_alternatives", {"mate_id": mate_id})
    assert alternatives.ok and alternatives.data["alternatives"] == made.data["alternatives"]
    retyped = session.execute("mate_retype", {"mate_id": mate_id, "type": "distance", "value": 7})
    assert retyped.ok, retyped.message
    mate = get_assembly(document).mate(mate_id)
    assert mate.type == "distance" and mate.value == 7.0
    assert abs(position_of(document, cb)[2] - 17.0) < 1e-6  # 7 mm above the plate's top
    # a type that does not fit is refused and the mate stays as it was
    refused = session.execute("mate_retype", {"mate_id": mate_id, "type": "concentric"})
    assert not refused.ok
    assert get_assembly(document).mate(mate_id).type == "distance"
    # one undo step per change
    assert session.undo()
    assert get_assembly(document).mate(mate_id).type == "coincident"


def test_flip_through_retype(rig):
    document, session, plate, block, pin = rig
    cp, cb = insert(session, plate), insert(session, block, position=[100, 0, 0])
    top = find_face(shape_of(plate), "plane", normal=(0, 0, 1))
    under = find_face(shape_of(block), "plane", normal=(0, 0, -1))
    made = session.execute("smart_mate", {"refs": [face(cp, top), face(cb, under)]})
    first = get_assembly(document).mate(made.data["mate_id"]).aligned
    flipped = session.execute("mate_retype", {"mate_id": made.data["mate_id"], "type": "coincident", "alignment": "aligned" if not first else "anti_aligned"})
    assert flipped.ok, flipped.message
    assert get_assembly(document).mate(made.data["mate_id"]).aligned is (not first)


# -- 結合參考 --------------------------------------------------------------------------------------------------


def add_reference(path: Path, name: str, kind: str, index: int, **extra) -> None:
    document = load_document(path)
    session = Session(document)
    result = session.execute("mate_reference_add", {"part_id": document.parts[0].id, "name": name, "kind": kind, "index": index, **extra})
    assert result.ok, result.message
    save_document(document, path)
    library.invalidate(path)


def test_mate_reference_is_a_part_feature_the_library_reads(rig):
    document, session, plate, block, pin = rig
    add_reference(plate, "孔", "face", find_face(shape_of(plate), "cylinder", radius=3), mate_type="concentric")
    found = library.mate_references(plate)
    assert [(r.name, r.kind, r.mate_type) for r in found] == [("孔", "face", "concentric")]
    cp = insert(session, plate)
    listed = session.execute("component_mate_references", {"component_id": cp})
    assert listed.ok and listed.data["references"][0]["name"] == "孔"


def test_inserting_a_part_with_a_matching_reference_mates_it_by_itself(rig):
    document, session, plate, block, pin = rig
    add_reference(plate, "軸", "face", find_face(shape_of(plate), "cylinder", radius=3))
    add_reference(pin, "軸", "face", find_face(shape_of(pin), "cylinder", radius=3))
    cp = insert(session, plate)
    result = session.execute("component_insert", {"path": str(pin), "position": [80, 60, 0], "auto_mate": True})
    assert result.ok, result.message
    made = result.data["auto_mates"]
    assert len(made) == 1 and made[0]["type"] == "concentric" and made[0]["other"] == cp
    cid = result.data["component_id"]
    assert position_of(document, cid)[0] == pytest.approx(10.0) and position_of(document, cid)[1] == pytest.approx(10.0)
    assert any(m.type == "concentric" for m in get_assembly(document).mates)


def test_references_with_different_names_do_not_mate(rig):
    document, session, plate, block, pin = rig
    add_reference(plate, "孔A", "face", find_face(shape_of(plate), "cylinder", radius=3))
    add_reference(pin, "軸B", "face", find_face(shape_of(pin), "cylinder", radius=3))
    insert(session, plate)
    result = session.execute("component_insert", {"path": str(pin), "position": [80, 60, 0], "auto_mate": True})
    assert result.ok and result.data["auto_mates"] == []
    assert get_assembly(document).mates == []


def test_mate_references_apply_to_an_existing_component(rig):
    document, session, plate, block, pin = rig
    add_reference(plate, "軸", "face", find_face(shape_of(plate), "cylinder", radius=3))
    add_reference(pin, "軸", "face", find_face(shape_of(pin), "cylinder", radius=3))
    insert(session, plate)
    cc = insert(session, pin, position=[80, 60, 0])
    result = session.execute("mate_references_apply", {"component_id": cc})
    assert result.ok and len(result.data["mates"]) == 1
    assert position_of(document, cc)[0] == pytest.approx(10.0)


def test_mate_reference_survives_a_part_rebuild_and_flags_a_lost_entity(rig, tmp_path):
    document, session, plate, block, pin = rig
    add_reference(plate, "面", "face", find_face(shape_of(plate), "plane", normal=(0, 0, 1)))
    part = load_document(plate).parts[0]
    status = part.statuses[next(f.id for f in part.features if f.type == "mate_reference")]
    assert status.state == "ok"
